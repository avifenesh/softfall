// Softfall's presence on the desktop: the orb, its cursor, and the input it sends.
// The brain is a child process on private pipes, so no other program can ask for input.
import Cairo from 'cairo';
import Atk from 'gi://Atk';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Mtk from 'gi://Mtk';
import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';
import Shell from 'gi://Shell';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PointerWatcher from 'resource:///org/gnome/shell/ui/pointerWatcher.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const ORB = 52;  // what a click reaches at a fixed place
const GLOW = 18;  // how far the light around a window reaches
const FIELD = 128, TRAVEL = 200;  // the pictures of the orb and of the cursor, with room for light and trail
const RESTING = ['listening', 'watching', 'muted'];
const WORKING = ['thinking', 'acting', 'hold', 'paused'];
const STOPPABLE = ['thinking', 'acting', 'hold'];
const BREATH_MS = 66;  // between two pictures of an orb at rest
const ICE = [0.56, 0.85, 1.0];
Gio._promisify(Shell.Screenshot.prototype, 'screenshot_stage_to_content');
Gio._promisify(Shell.Screenshot, 'composite_to_stream');
const OWN_INPUT_MS = 180;
const far = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const now = () => GLib.get_monotonic_time() / 1000;

import {Motion, paint} from './drop.js';

export default class Softfall extends Extension {
    enable() {
        Main.wm.addKeybinding('toggle', this.getSettings(), Meta.KeyBindingFlags.IGNORE_AUTOREPEAT,
            Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW, () => this.toggle());
        // Toggle is for the launcher icon. Request is for other agents (mcp.py): it needs an open orb and
        // the brain refuses it unless the user allowed it in settings.
        this._requests = new Map();
        this._bus = Gio.DBusExportedObject.wrapJSObject(
            `<node><interface name="io.softfall.Desktop"><method name="Toggle"/>
            <method name="Request"><arg type="s" direction="in"/><arg type="s" direction="out"/></method></interface></node>`,
            {
                Toggle: () => this.toggle(),
                RequestAsync: ([text], call) => {
                    if (!this._brain) {
                        call.return_value(new GLib.Variant('(s)', ['Softfall is closed. The user has to open it first.']));
                        return;
                    }
                    const id = GLib.uuid_string_random();
                    this._requests.set(id, call);
                    this._send({t: 'request', id, text});
                },
            });
        this._bus.export(Gio.DBus.session, '/io/softfall/Desktop');
    }

    disable() {
        // The lock screen disables extensions, which also ends the session and the microphone.
        this.close(true);
        if (this._exitTimers) {
            for (const [id, brain] of this._exitTimers) {
                GLib.source_remove(id);
                try {
                    brain.force_exit();
                } catch {}
            }
            this._exitTimers.clear();
        }
        this._bus.unexport();
        this._bus = null;
        Main.wm.removeKeybinding('toggle');
    }

    toggle() {
        if (this._brain)
            this.close();
        else
            this.open();
    }

    open() {
        this._drop = new Motion();
        this._glowing = false;  // in the color of a question
        this._goal = this._light = this._tapped = null;  // the control in hand, the window with light around it, when it clicked
        this._holdMs = 1;
        this._holdEnd = 0;
        this._holdFrom = 0;
        this._holdExtendAt = 0;
        this._plan = [];
        this._breathing = false;
        this._ownInput = 0;
        this._timers = new Set();
        this._actionTimers = new Set();
        this._exitTimers = this._exitTimers || new Map();
        this._typing = null;
        this._dragging = false;
        this._scrolling = null;
        this._seeToken = null;
        this._seeActive = 0;
        this._idleId = 0;
        this._escape = 0;
        this._escapeId = 0;
        this._entryStageId = 0;
        this._muted = false;
        this._marks = [];
        this._sheets = [];

        const launcher = new Gio.SubprocessLauncher({
            flags: Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE,
        });
        // The extension directory is a link into the project, so ".." is the project.
        this._brain = launcher.spawnv(['/usr/bin/python3', `${this.path}/../softfall/brain.py`]);
        const seat = Clutter.get_default_backend().get_default_seat();
        this._pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        this._keys = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        this._build();
        this._in = this._brain.get_stdin_pipe();
        this._read(new Gio.DataInputStream({base_stream: this._brain.get_stdout_pipe()}), this._brain);

        this._focusId = global.display.connect('notify::focus-window', () => {
            this._follow();
            this._sendDesk();
            if (this._typing && global.display.focus_window !== this._typing.targetWin)
                this._finishTyping(false);
        });
        // A screen that comes or goes moves the edges the orb and the drawings hang on.
        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => {
            this._place(this._where);
            const marks = this._marks.map(({key: _k, born: _b, ...rest}) => rest);
            this._drawMarks([]);
            this._drawMarks(marks);
        });
        this._follow();
        const idle = global.backend.get_core_idle_monitor();
        const watch = () => {
            if (!this._brain)
                return;
            this._idleId = idle.add_user_active_watch(() => {
                this._idleId = 0;
                if (now() - this._ownInput > OWN_INPUT_MS)
                    this._send({t: 'user'});
                this._later(120, watch);
            });
        };
        watch();
        this._sendDesk();
    }

    close(immediate = false) {
        if (!this._brain)
            return;
        const brain = this._brain;
        this._brain = null;
        this._seeToken = null;
        this._seeActive = 0;
        for (const call of this._requests.values())
            call.return_value(new GLib.Variant('(s)', ['The user closed Softfall.']));
        this._requests.clear();
        try {
            this._in.close(null);
        } catch {}
        if (immediate) {
            try {
                brain.force_exit();
            } catch {}
        } else {
            this._exitTimers = this._exitTimers || new Map();
            const exitId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1500, () => {
                this._exitTimers?.delete(exitId);
                try {
                    brain.force_exit();
                } catch {}
                return GLib.SOURCE_REMOVE;
            });
            this._exitTimers.set(exitId, brain);
        }
        this._grabEscape(false);
        this._dismissEntry();
        this._cancelActions();
        for (const id of this._timers)
            GLib.source_remove(id);
        this._timers.clear();
        global.display.disconnect(this._focusId);
        Main.layoutManager.disconnect(this._monitorsId);
        this._follow(null);
        this._watched.remove();
        this._drawMarks([]);
        this._drawPlan([]);
        this._menu?.destroy();
        this._menu = null;
        if (this._idleId) {
            global.backend.get_core_idle_monitor().remove_watch(this._idleId);
            this._idleId = 0;
        }
        this._pointer = this._keys = null;
        this._frames.stop();
        for (const actor of [this._cursor, this._hit, this._over, this._notes])
            actor.destroy();
        const orb = this._orb;
        this._orb = null;
        if (immediate) {
            orb?.destroy();
        } else if (orb) {
            orb.ease({opacity: 0, scale_x: 0.6, scale_y: 0.6, duration: 160,
                mode: Clutter.AnimationMode.EASE_IN_QUAD, onComplete: () => orb.destroy()});
        }
    }

    _later(ms, fn) {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._timers.delete(id);
            fn();
            return GLib.SOURCE_REMOVE;
        });
        this._timers.add(id);
        return id;
    }

    _laterAction(ms, fn) {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._timers.delete(id);
            this._actionTimers.delete(id);
            fn();
            return GLib.SOURCE_REMOVE;
        });
        this._timers.add(id);
        this._actionTimers.add(id);
        return id;
    }

    _finishTyping(ok) {
        const job = this._typing;
        if (!job)
            return;
        this._typing = null;
        if (job.id !== undefined)
            this._send({t: 'done', id: job.id, ok, typed: job.typed});
    }

    _cancelActions() {
        for (const id of this._actionTimers) {
            GLib.source_remove(id);
            this._timers.delete(id);
        }
        this._actionTimers.clear();
        if (this._dragging && this._pointer) {
            this._dragging = false;
            this._ownInput = now();
            this._pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
        }
        if (this._scrolling) {
            const scroll = this._scrolling;
            this._scrolling = null;
            if (scroll.id !== undefined)
                this._send({t: 'done', id: scroll.id, ok: false});
        }
        this._finishTyping(false);
    }

    // ---- what you see

    _build() {
        this._over = new St.Widget();
        this._notes = new St.Widget();
        this._glow = new St.DrawingArea({opacity: 0, visible: false});
        this._glow.connect('repaint', area => this._paintGlow(area));
        this._sweepBox = new St.Widget({clip_to_allocation: true, visible: false});
        this._sweep = new St.Widget({style_class: 'softfall-sweep'});
        this._sweepBox.add_child(this._sweep);
        this._target = new St.Widget({style_class: 'softfall-target', opacity: 0, visible: false});
        this._ring = new St.DrawingArea({visible: false});
        this._ring.connect('repaint', area => this._paintRing(area));
        this._caption = new St.Label({style_class: 'softfall-caption', opacity: 0, visible: false});
        this._caption.clutter_text.line_wrap = true;
        for (const actor of [this._glow, this._sweepBox, this._target, this._ring])
            this._over.add_child(actor);
        this._notes.add_child(this._caption);

        this._orb = new St.DrawingArea({width: FIELD, height: FIELD, opacity: 0, scale_x: 0.6, scale_y: 0.6});
        this._orb.set_pivot_point(0.5, 0.5);
        this._orb.connect('repaint', area => this._paintDrop(area, FIELD, false));
        this._cursor = new St.DrawingArea({width: TRAVEL, height: TRAVEL, visible: false});
        this._cursor.connect('repaint', area => this._paintDrop(area, TRAVEL, true));
        // What takes the clicks. Beside the pointer it does so only once the pointer rests on it.
        this._hit = new St.Widget({width: ORB, height: ORB, reactive: true, accessible_name: 'Softfall', accessible_role: Atk.Role.PUSH_BUTTON});
        this._hit.connect('button-press-event', (_, event) => {
            if (event.get_button() === Clutter.BUTTON_SECONDARY) {
                this._openMenu();
            } else if (WORKING.includes(this._drop.state)) {
                this._cancelActions();
                this._send({t: 'stop'});
            } else {
                this._ask();
            }
            return Clutter.EVENT_STOP;
        });
        for (const actor of [this._over, this._notes, this._orb, this._cursor, this._hit])
            Main.layoutManager.addTopChrome(actor);
        this._orb.ease({opacity: 255, scale_x: 1, scale_y: 1, duration: 220,
            mode: Clutter.AnimationMode.EASE_OUT_BACK});

        this._frames = new Clutter.Timeline({actor: this._over, duration: 60000, repeat_count: -1});
        this._frames.connect('new-frame', () => this._frame());
        this._place('pointer');
        this._frames.start();
        this._watched = PointerWatcher.getPointerWatcher().addWatch(16, (x, y) => this._pointed(x, y));
    }

    // The drop rests below the pointer, on the side with room.
    _pointed(x, y) {
        const drop = this._drop;
        if (drop.fixed || now() - this._ownInput < OWN_INPUT_MS)
            return;
        const mon = this._monitorAt(x, y);
        if (!mon)
            return;
        const want = [x + (x + 44 > mon.x + mon.width ? -25 : 25), y + (y + 46 > mon.y + mon.height ? -25 : 27)];
        drop.frozen = !!this._entry || !!this._menu?.isOpen;
        drop.point(x, y, want, now());
        this._wake();
    }

    _primaryMonitor() {
        return Main.layoutManager.primaryMonitor ?? Main.layoutManager.monitors?.[0] ?? null;
    }

    _monitorAt(x, y) {
        return Main.layoutManager.monitors.find(m => x >= m.x && x < m.x + m.width && y >= m.y && y < m.y + m.height) ?? this._primaryMonitor();
    }

    _frame() {
        const drop = this._drop, t = now(), was = drop.away ? drop.at : drop.home, leaned = drop.lean;
        drop.still = !St.Settings.get().enable_animations;
        const moves = drop.step(t), here = drop.away ? drop.at : drop.home;
        this._orb.visible = drop.fixed || !drop.away;
        this._orb.set_position(drop.home[0] - FIELD / 2, drop.home[1] - FIELD / 2);
        this._cursor.visible = drop.away;
        this._hit.reactive = drop.armed && (drop.fixed || !drop.away);
        this._hit.set_position(Math.round(drop.home[0] - this._hit.width / 2), Math.round(drop.home[1] - this._hit.height / 2));
        if (drop.away) {
            this._cursor.set_position(drop.at[0] - TRAVEL / 2, drop.at[1] - TRAVEL / 2);
            this._cursor.queue_repaint();
        } else {
            this._goal = null;
        }
        this._orb.queue_repaint();
        if (this._caption.visible && !this._goal && (far(here, was) > 0 || drop.lean !== leaned))
            this._settle();
        const wave = this._tapped !== null && t - this._tapped < 500;
        this._ring.visible = this._held() || wave;
        if (this._ring.visible)
            this._ring.queue_repaint();
        if (t < this._drawing)
            this._sheets.forEach(s => s.queue_repaint());
        else if (!moves && !this._ring.visible)
            this._calm();
    }

    // At rest the orb only breathes, which needs few pictures, and none when it is muted.
    _calm() {
        this._frames.stop();
        if (this._breathing)
            return;
        const breathe = () => {
            this._breathing = !this._frames.is_playing() && this._drop.state !== 'muted' && St.Settings.get().enable_animations;
            if (!this._breathing)
                return;
            if (this._drop.step(now()))
                this._wake();
            this._orb.queue_repaint();
            this._later(BREATH_MS, breathe);
        };
        breathe();
    }

    _wake() {
        if (!this._frames.is_playing())
            this._frames.start();
    }

    // Beside the pointer, or at a fixed place.
    _place(where) {
        this._where = where;
        const mon = this._primaryMonitor(), drop = this._drop;
        const [row, side] = where.split('-');
        drop.fixed = where !== 'pointer';
        drop.armed = drop.fixed;
        this._low = row === 'bottom';
        const size = drop.fixed ? ORB : 32;
        this._hit.set_size(size, size);
        if (!mon)
            return;
        if (drop.fixed) {
            const x = {left: 24 + ORB / 2, right: mon.width - ORB / 2 - 24}[side] ?? mon.width / 2;
            drop.home = [mon.x + x, mon.y + (this._low ? mon.height - ORB / 2 - 34 : 34 + ORB / 2)];
        } else {
            this._pointed(...global.get_pointer());
            drop.home = drop.want ?? drop.home;
        }
        this._wake();
    }

    // Under the control in hand, else next to the drop, and inside the screen.
    _beside(actor, width, height, goal = null) {
        const drop = this._drop, [x, y] = drop.away ? drop.at : drop.home;
        const mon = this._monitorAt(x, y);
        if (!mon)
            return;
        let left, top;
        if (goal) {
            left = goal.x + goal.w / 2 - width / 2;
            top = goal.y + goal.h + 12;
            if (top + height > mon.y + mon.height - 8)
                top = goal.y - height - 12;
        } else if (drop.fixed && !drop.away) {
            left = x - width / 2;
            top = this._low ? y - ORB / 2 - height - 4 : y + ORB / 2 + 4;
        } else {
            left = x + 22 + 16 * drop.lean;
            top = y - 17 + (drop.away ? 14 : 0);
            if (left + width > mon.x + mon.width - 8)
                left = x - 22 - width - (drop.away ? 0 : 26);
        }
        left = Math.max(mon.x + 8, Math.min(left, mon.x + mon.width - width - 8));
        actor.set_position(Math.round(left), Math.round(Math.max(mon.y + 8, Math.min(top, mon.y + mon.height - height - 8))));
    }

    _settle() {
        const width = Math.min(this._caption.get_preferred_width(-1)[1], 460);
        this._beside(this._caption, width, this._caption.get_preferred_height(width)[1], this._goal);
    }

    // Right click on the orb.
    _openMenu() {
        this._menu?.destroy();
        const menu = this._menu = new PopupMenu.PopupMenu(this._hit, 0.5, this._low ? St.Side.BOTTOM : St.Side.TOP);
        Main.uiGroup.add_child(menu.actor);
        this._menus = new PopupMenu.PopupMenuManager(this._hit);
        this._menus.addMenu(menu);
        menu.addAction(this._muted ? 'Listen again' : 'Mute', () => this._send({t: 'mute'}));
        if (this._marks.length)
            menu.addAction('Clear the screen', () => this._send({t: 'clear'}));
        menu.addAction('Settings', () => this._settings());
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addAction('Close', () => this._later(1, () => this.close()));
        menu.open();
    }

    // What Softfall drew: rings, boxes, arrows and notes, over everything and never in the way of a click.
    _drawMarks(items) {
        const old = new Map(this._marks.map(m => [m.key, m.born]));
        this._marks = items.map(m => {
            const key = JSON.stringify(m);
            return {...m, key, born: old.get(key) ?? now()};
        });
        this._drawing = now() + 600;
        this._wake();
        if (!items.length) {
            this._sheets.forEach(s => s.destroy());
            this._sheets = [];
            return;
        }
        if (!this._sheets.length) {
            this._sheets = Main.layoutManager.monitors.map(mon => {
                const sheet = new St.DrawingArea({x: mon.x, y: mon.y, width: mon.width, height: mon.height, reactive: false});
                sheet.connect('repaint', area => this._paintMarks(area, mon));
                Main.layoutManager.addTopChrome(sheet);
                const parent = sheet.get_parent();
                if (parent && this._notes.get_parent() === parent)
                    parent.set_child_below_sibling(sheet, this._notes);
                return sheet;
            });
        }
        this._sheets.forEach(s => s.queue_repaint());
    }

    // Nudge a Guide Mode pill vertically away from already-placed pills so nearby labels stay readable.
    _placePill(left, top, pw, ph, mon, placed) {
        const gap = 6;
        left = Math.max(mon.x + 8, Math.min(left, mon.x + mon.width - pw - 8));
        top = Math.max(mon.y + 8, Math.min(top, mon.y + mon.height - ph - 8));
        const initialTop = top;
        const hits = y => placed.filter(r =>
            left < r.left + r.w + gap && left + pw + gap > r.left &&
            y < r.top + r.h + gap && y + ph + gap > r.top);
        let collided = hits(top);
        for (let i = 0; collided.length && i < 12; i++) {
            const nextTop = Math.max(...collided.map(r => r.top + r.h)) + gap;
            if (nextTop + ph > mon.y + mon.height - 8)
                break;
            top = nextTop;
            collided = hits(top);
        }
        if (collided.length) {
            top = initialTop;
            collided = hits(top);
            for (let i = 0; collided.length && i < 12; i++) {
                const nextTop = Math.min(...collided.map(r => r.top)) - ph - gap;
                if (nextTop < mon.y + 8)
                    break;
                top = nextTop;
                collided = hits(top);
            }
        }
        top = Math.max(mon.y + 8, Math.min(top, mon.y + mon.height - ph - 8));
        return [left, top];
    }

    _paintMarks(area, mon) {
        const cr = area.get_context();
        cr.translate(-mon.x, -mon.y);
        cr.setLineCap(1);
        cr.setLineJoin(1);
        const still = !St.Settings.get().enable_animations;
        let edge = mon.y + 96;
        const placed = [];
        for (const m of this._marks) {
            const k = still ? 1 : 1 - (1 - Math.min(1, (now() - m.born) / 380)) ** 3;
            const pen = path => {
                for (const [width, color, alpha] of [[7, [0.04, 0.05, 0.08], 0.38], [3.2, ICE, 0.96]]) {
                    path();
                    cr.setLineWidth(width);
                    cr.setSourceRGBA(...color, alpha * k);
                    cr.stroke();
                }
            };
            const {x, y, w = 0, h = 0} = m;
            if (x !== undefined && m.shape !== 'note') {
                let l, t, r, b;
                if (m.shape === 'arrow') {
                    l = Math.min(x, m.x2) - 20;
                    t = Math.min(y, m.y2) - 20;
                    r = Math.max(x, m.x2) + 20;
                    b = Math.max(y, m.y2) + 20;
                } else {
                    const pad = Math.max(24, w * 0.2 + 12, h * 0.2 + 12);
                    l = x - pad;
                    t = y - pad;
                    r = x + w + pad;
                    b = y + h + pad;
                }
                if (r > mon.x && l < mon.x + mon.width && b > mon.y && t < mon.y + mon.height) {
                    if (m.shape === 'circle') {
                        pen(() => {
                            cr.save();
                            cr.translate(x + w / 2, y + h / 2);
                            cr.scale(Math.max(16, w / 2 * 1.2 + 6), Math.max(16, h / 2 * 1.2 + 6));
                            cr.newPath();
                            cr.arc(0, 0, 1, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * k);
                            cr.restore();
                        });
                    } else if (m.shape === 'box') {
                        pen(() => {
                            const [bl, bt, br, bb, c] = [x - 6, y - 6, x + w + 6, y + h + 6, 9];
                            cr.newPath();
                            cr.arc(br - c, bt + c, c, -Math.PI / 2, 0);
                            cr.arc(br - c, bb - c, c, 0, Math.PI / 2);
                            cr.arc(bl + c, bb - c, c, Math.PI / 2, Math.PI);
                            cr.arc(bl + c, bt + c, c, Math.PI, 1.5 * Math.PI);
                            cr.closePath();
                        });
                    } else if (m.shape === 'arrow') {
                        pen(() => {
                            const [ex, ey] = [x + (m.x2 - x) * k, y + (m.y2 - y) * k];
                            const turn = Math.atan2(m.y2 - y, m.x2 - x);
                            cr.newPath();
                            cr.moveTo(x, y);
                            cr.lineTo(ex, ey);
                            for (const side of [2.6, -2.6]) {
                                cr.moveTo(ex, ey);
                                cr.lineTo(ex + 15 * Math.cos(turn + side), ey + 15 * Math.sin(turn + side));
                            }
                        });
                    }
                }
            }
            if (!m.text)
                continue;
            if (x === undefined) {
                if (mon !== this._primaryMonitor())
                    continue;
            } else {
                const [ax, ay] = m.shape === 'note' || m.shape === 'arrow' ? [x, y] : [x + w / 2, y + h / 2];
                if (this._monitorAt(ax, ay) !== mon)
                    continue;
            }
            const layout = PangoCairo.create_layout(cr);
            layout.set_font_description(Pango.FontDescription.from_string('Sans 500 10.5'));
            layout.set_width(300 * Pango.SCALE);
            layout.set_wrap(Pango.WrapMode.WORD_CHAR);
            layout.set_text(m.text, -1);
            const [tw, th] = layout.get_pixel_size();
            const [pw, ph] = [tw + 24, th + 14];
            let left, top;
            if (x === undefined) {
                [left, top] = this._placePill(mon.x + mon.width - pw - 24, edge, pw, ph, mon, placed);
                edge = Math.max(edge, top + ph + 8);
            } else {
                left = m.shape === 'note' ? x : m.shape === 'arrow' ? x - pw / 2 : x + w / 2 - pw / 2;
                top = m.shape === 'note' ? y : m.shape === 'arrow' ? (m.y2 < y ? y + 8 : y - ph - 8) : y + h + 16 + h * 0.1;
                if (top + ph > mon.y + mon.height - 8)
                    top = y - ph - 16;
                [left, top] = this._placePill(left, top, pw, ph, mon, placed);
            }
            placed.push({left, top, w: pw, h: ph});
            const c = Math.min(13, ph / 2);
            cr.newPath();
            cr.arc(left + pw - c, top + c, c, -Math.PI / 2, 0);
            cr.arc(left + pw - c, top + ph - c, c, 0, Math.PI / 2);
            cr.arc(left + c, top + ph - c, c, Math.PI / 2, Math.PI);
            cr.arc(left + c, top + c, c, Math.PI, 1.5 * Math.PI);
            cr.closePath();
            cr.setSourceRGBA(0.07, 0.075, 0.094, 0.96 * k);
            cr.fill();
            cr.setSourceRGBA(0.957, 0.96, 0.973, k);
            cr.moveTo(left + 12, top + 7);
            PangoCairo.show_layout(cr, layout);
        }
        if (mon === this._primaryMonitor() && this._marks.length) {
            const earliest = Math.min(...this._marks.map(m => m.born));
            const k = still ? 1 : 1 - (1 - Math.min(1, (now() - earliest) / 380)) ** 3;
            const layout = PangoCairo.create_layout(cr);
            layout.set_font_description(Pango.FontDescription.from_string('Sans 500 9.5'));
            layout.set_text('Clear marks · say “clear”', -1);
            const [tw, th] = layout.get_pixel_size();
            const [pw, ph] = [tw + 20, th + 10];
            const [left, top] = this._placePill(mon.x + mon.width - pw - 24, mon.y + mon.height - ph - 24, pw, ph, mon, placed);
            const c = Math.min(11, ph / 2);
            cr.newPath();
            cr.arc(left + pw - c, top + c, c, -Math.PI / 2, 0);
            cr.arc(left + pw - c, top + ph - c, c, 0, Math.PI / 2);
            cr.arc(left + c, top + ph - c, c, Math.PI / 2, Math.PI);
            cr.arc(left + c, top + c, c, Math.PI, 1.5 * Math.PI);
            cr.closePath();
            cr.setSourceRGBA(0.07, 0.075, 0.094, 0.72 * k);
            cr.fillPreserve();
            cr.setLineWidth(1);
            cr.setSourceRGBA(...ICE, 0.22 * k);
            cr.stroke();
            cr.setSourceRGBA(0.90, 0.92, 0.96, 0.80 * k);
            cr.moveTo(left + 10, top + 5);
            PangoCairo.show_layout(cr, layout);
        }
        cr.$dispose();
    }

    _settings() {
        try {
            Gio.Subprocess.new(['/usr/bin/python3', `${this.path}/../softfall/window.py`], Gio.SubprocessFlags.NONE);
        } catch (e) {
            console.error(`Softfall: ${e}`);
        }
    }

    // What remains of the countdown, from 1 to 0.
    _left() {
        if (this._drop.state !== 'hold')
            return null;
        const t = now();
        const target = Math.max(0, Math.min(1, (this._holdEnd - t) / Math.max(1, this._holdMs)));
        if (this._holdExtendAt && St.Settings.get().enable_animations && t - this._holdExtendAt < 180) {
            const k = 1 - (1 - (t - this._holdExtendAt) / 180) ** 3;
            return this._holdFrom + (target - this._holdFrom) * k;
        }
        return target;
    }

    _extendHold(ms) {
        if (this._drop.state !== 'hold' || !(ms > 0))
            return;
        const t = now();
        this._holdFrom = this._left() ?? 0;
        this._holdExtendAt = t;
        this._holdMs = Math.max(this._holdMs || 1, ms);
        this._holdEnd = t + ms;
        this._wake();
        if (this._caption.visible && this._said) {
            const cap = this._caption, turn = this._said = {};
            cap.remove_all_transitions();
            cap.opacity = 255;
            this._later(ms, () => this._said === turn && cap.ease({opacity: 0, duration: 320, onComplete: () => cap.hide()}));
        }
    }

    _held() {
        return this._drop.state === 'hold' && !!this._goal;
    }

    _paintDrop(area, size, away) {
        const cr = area.get_context();
        paint(cr, size / 2, size / 2, this._drop.look(now(), away, this._goal ? null : this._left()));
        cr.$dispose();
    }

    // Time runs out around the control. After a click a wave leaves from it.
    _paintRing(area) {
        const cr = area.get_context(), [w, h] = area.get_surface_size();
        const k = this._tapped === null ? 1 : (now() - this._tapped) / 450;
        if (this._held()) {
            const wide = w - 40, tall = h - 40, c = Math.min(18, wide / 2, tall / 2), [l, t, r, b] = [20, 20, w - 20, h - 20];
            cr.newPath();
            cr.arc(r - c, t + c, c, -Math.PI / 2, 0);
            cr.arc(r - c, b - c, c, 0, Math.PI / 2);
            cr.arc(l + c, b - c, c, Math.PI / 2, Math.PI);
            cr.arc(l + c, t + c, c, Math.PI, 1.5 * Math.PI);
            cr.closePath();
            cr.setLineWidth(3.5);
            cr.setLineCap(Cairo.LineCap.ROUND);
            cr.setSourceRGBA(1, 0.78, 0.42, 0.35);
            cr.strokePreserve();
            const whole = 2 * (wide + tall - 4 * c) + 2 * Math.PI * c;
            cr.setDash([Math.max(0.01, whole * this._left()), whole], 0);
            cr.setSourceRGBA(0.94, 0.59, 0.12, 1);
            cr.stroke();
        } else if (k >= 0 && k < 1) {
            cr.newPath();
            cr.arc(w / 2, h / 2, 6 + 24 * (1 - (1 - k) ** 3), 0, 2 * Math.PI);
            cr.setLineWidth(2.5);
            cr.setSourceRGBA(0.18, 0.58, 0.90, 1 - k);
            cr.stroke();
        }
        cr.$dispose();
    }

    // Only outside the edge: a shadow of the stylesheet would color the whole window.
    _paintGlow(area) {
        const cr = area.get_context(), [w, h] = area.get_surface_size();
        const color = this._glowing ? [1, 0.78, 0.42] : [0.56, 0.85, 1];
        const edge = out => {
            const c = 12 + out, l = GLOW - out, t = GLOW - out, r = w - l, b = h - t;
            cr.newSubPath();
            cr.arc(r - c, t + c, c, -Math.PI / 2, 0);
            cr.arc(r - c, b - c, c, 0, Math.PI / 2);
            cr.arc(l + c, b - c, c, Math.PI / 2, Math.PI);
            cr.arc(l + c, t + c, c, Math.PI, 1.5 * Math.PI);
            cr.closePath();
        };
        cr.setLineWidth(1.5);
        for (let out = 1; out < GLOW - 1; out += 1.5) {
            edge(out);
            cr.setSourceRGBA(...color, 0.42 * (1 - out / GLOW) ** 2);
            cr.stroke();
        }
        edge(-1);
        cr.setLineWidth(2);
        cr.setSourceRGBA(...color, 0.75);
        cr.stroke();
        cr.$dispose();
    }

    _setState(state) {
        this._drop.setState(state, now());
        this._wake();
        if (this._glowing !== (state === 'hold')) {
            this._glowing = state === 'hold';
            this._glow.queue_repaint();
        }
        if (RESTING.includes(state) || state === 'paused')
            this._cancelActions();
        if (RESTING.includes(state)) {
            this._shine(null);
            this._drawPlan([]);
        }
        this._grabEscape(STOPPABLE.includes(state));
    }

    // maybe: words that may still change, shown faintly.
    _say(text, ms, maybe = '') {
        const cap = this._caption;
        cap.remove_all_transitions();
        // A timer and not the delay of an animation, which is nothing at all when animations are off.
        const hide = duration => cap.ease({opacity: 0, duration, onComplete: () => cap.hide()});
        const turn = this._said = {};
        if (!text && !maybe) {
            hide(200);
            return;
        }
        const plain = GLib.markup_escape_text(text, -1);
        cap.clutter_text.set_markup(maybe ? `${plain}<span alpha="50%">${text ? ' ' : ''}${GLib.markup_escape_text(maybe, -1)}</span>` : plain);
        cap.show();
        this._settle();
        cap.ease({opacity: 255, duration: 140});
        this._later(140 + ms, () => this._said === turn && hide(320));
    }

    _glide({x, y, w, h, ms, tap}) {
        const drop = this._drop;
        drop.go(x + w / 2, y + h / 2, ms, now());
        this._wake();
        const small = w >= 4 && h >= 4 && w * h <= 400000;
        const goal = this._goal = small ? {x, y, w, h} : {x: x + w / 2 - 14, y: y + h / 2 - 14, w: 28, h: 28};
        const [rw, rh] = [Math.max(goal.w, 28) + 50, Math.max(goal.h, 28) + 50];
        this._ring.set_position(Math.round(goal.x + goal.w / 2 - rw / 2), Math.round(goal.y + goal.h / 2 - rh / 2));
        this._ring.set_size(Math.round(rw), Math.round(rh));
        this._tapped = tap && St.Settings.get().enable_animations ? now() + ms : null;
        if (this._caption.visible)
            this._settle();
        if (!small)
            return;
        // It lights up before the cursor is there.
        const box = this._target;
        box.remove_all_transitions();
        box.set_position(x - 4, y - 4);
        box.set_size(w + 8, h + 8);
        box.opacity = 0;
        box.show();
        box.ease({opacity: 255, duration: 90});
        const turn = this._boxed = {};
        this._later(ms + 350, () => this._boxed === turn &&
            box.ease({opacity: 0, duration: 260, onComplete: () => box.hide()}));
    }

    // Light around the window it works in. A window that fills the screen shows it inside its edge.
    _shine(box, read = false) {
        const glow = this._glow, drop = this._drop;
        if (!box || drop.resting) {
            if (this._light)
                glow.ease({opacity: 0, duration: 500, onComplete: () => glow.hide()});
            this._light = drop.light = null;
            return;
        }
        const mon = this._monitorAt(box.x + box.w / 2, box.y + box.h / 2);
        if (!mon)
            return;
        const l = Math.max(box.x - 2, mon.x), t = Math.max(box.y - 2, mon.y);
        const w = Math.min(box.x + box.w + 2, mon.x + mon.width) - l, h = Math.min(box.y + box.h + 2, mon.y + mon.height) - t;
        if (w < 40 || h < 40)
            return;
        drop.light = [l + w / 2, t + h / 2];
        glow.set_position(l - GLOW, t - GLOW);
        glow.set_size(w + 2 * GLOW, h + 2 * GLOW);
        if (!this._light) {
            glow.remove_all_transitions();
            glow.show();
            glow.ease({opacity: 255, duration: 280});
        }
        this._light = box;
        if (!read || !St.Settings.get().enable_animations)
            return;
        // Light passes over the window once while it is read.
        const tall = Math.min(70, h * 0.4), sweep = this._sweep;
        this._sweepBox.set_position(l, t);
        this._sweepBox.set_size(w, h);
        this._sweepBox.show();
        sweep.remove_all_transitions();
        sweep.set_size(w, tall);
        sweep.set_position(0, -tall);
        sweep.ease({y: h, duration: 1000, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, onComplete: () => this._sweepBox.hide()});
    }

    // What comes next, faintly: words in the field they will fill, and a number on each place.
    _drawPlan(items) {
        this._plan.forEach(a => a.destroy());
        this._plan = [];
        if (this._drop.resting)
            return;
        const lay = (actor, x, y) => {
            this._plan.push(actor);
            this._notes.insert_child_below(actor, this._caption);
            actor.set_position(Math.round(x), Math.round(y));
        };
        for (const {x, y, w, h, n, text} of items) {
            if (text) {
                const words = new St.Label({style_class: 'softfall-ghost', text, width: Math.max(10, w - 22)});
                words.clutter_text.ellipsize = Pango.EllipsizeMode.END;
                lay(words, x + 11, y + (Math.min(h, 40) - 18) / 2);
            }
            if (n)
                lay(new St.Label({style_class: 'softfall-number', text: `${n}`}), x - 7, y - 9);
        }
    }

    _ask() {
        if (this._entry)
            return;
        const entry = this._entry = new St.Entry({style_class: 'softfall-entry', hint_text: 'Tell Softfall what to do', can_focus: true});
        Main.layoutManager.addTopChrome(entry);
        this._beside(entry, 340, entry.get_preferred_height(340)[1]);
        this._drop.frozen = true;
        this._modal = Main.pushModal(entry, {actionMode: Shell.ActionMode.SYSTEM_MODAL});
        this._entryStageId = global.stage.connect('captured-event', (_, event) => {
            if (event.type() !== Clutter.EventType.BUTTON_PRESS)
                return Clutter.EVENT_PROPAGATE;
            const [ex, ey] = event.get_coords();
            const [bx, by] = entry.get_transformed_position();
            const [bw, bh] = entry.get_transformed_size();
            if (ex >= bx && ex <= bx + bw && ey >= by && ey <= by + bh)
                return Clutter.EVENT_PROPAGATE;
            this._dismissEntry();
            return Clutter.EVENT_STOP;
        });
        entry.grab_key_focus();
        entry.clutter_text.connect('activate', () => {
            const text = entry.get_text().trim();
            this._dismissEntry();
            if (text)
                this._send({t: 'text', text});
        });
        entry.clutter_text.connect('key-press-event', (_, event) => {
            if (event.get_key_symbol() !== Clutter.KEY_Escape)
                return Clutter.EVENT_PROPAGATE;
            this._dismissEntry();
            return Clutter.EVENT_STOP;
        });
    }

    _dismissEntry() {
        if (!this._entry)
            return;
        if (this._entryStageId) {
            global.stage.disconnect(this._entryStageId);
            this._entryStageId = 0;
        }
        Main.popModal(this._modal);
        this._entry.destroy();
        this._entry = this._modal = null;
        this._drop.frozen = false;
    }

    // Escape belongs to the apps except while Softfall is doing something.
    _grabEscape(on) {
        if (on) {
            if (this._escape)
                return;
            const action = global.display.grab_accelerator('Escape', Meta.KeyBindingFlags.NONE);
            if (!action)
                return;
            this._escape = action;
            Main.wm.allowKeybinding(Meta.external_binding_name_for_action(action), Shell.ActionMode.ALL);
            if (!this._escapeId) {
                this._escapeId = global.display.connect('accelerator-activated', (_, fired) => {
                    if (fired === this._escape) {
                        this._cancelActions();
                        this._send({t: 'stop'});
                    }
                });
            }
        } else {
            if (this._escapeId) {
                global.display.disconnect(this._escapeId);
                this._escapeId = 0;
            }
            if (this._escape) {
                global.display.ungrab_accelerator(this._escape);
                this._escape = 0;
            }
        }
    }

    // ---- what it does

    // A new title or place of the window in front matters too: a mark on it would point at nothing.
    _follow(win = global.display.focus_window) {
        for (const id of this._followed?.ids ?? [])
            this._followed.win.disconnect(id);
        const tell = () => {
            if (this._telling)
                return;
            this._telling = true;
            this._later(60, () => {
                this._telling = false;
                this._sendDesk();
            });
        };
        this._telling = false;
        this._followed = win ? {win, ids: ['notify::title', 'position-changed', 'size-changed'].map(s => win.connect(s, tell))} : null;
    }

    _sendDesk() {
        const describe = win => {
            const r = win.get_frame_rect(), b = win.get_buffer_rect();
            const app = Shell.WindowTracker.get_default().get_window_app(win);
            return {id: win.get_id(), title: win.get_title() ?? '', app: app?.get_name() ?? '', pid: win.get_pid(),
                x: r.x, y: r.y, w: r.width, h: r.height, shadow: [r.x - b.x, r.y - b.y, b.width]};
        };
        const wins = global.display.list_all_windows().filter(w => !w.skip_taskbar);
        const focus = global.display.focus_window;
        this._send({t: 'desk', focus: focus ? describe(focus) : null, windows: wins.map(describe)});
    }

    // What the focused window looks like, its open menus included. Streams PNG bytes over the private pipe (no file on disk).
    async _see(id, path = null) {
        let ok = false;
        const brain = this._brain;
        this._seeToken = id;
        const file = path ? Gio.File.new_for_path(path) : null;
        let wrote = false;
        try {
            const win = global.display.focus_window;
            const mon = Main.layoutManager.monitors[win?.get_monitor() ?? Main.layoutManager.primaryIndex]
                ?? this._primaryMonitor();
            if (!mon) {
                if (this._brain === brain)
                    this._send({t: 'done', id, ok: false});
                return;
            }
            let box = new Mtk.Rectangle({x: mon.x, y: mon.y, width: mon.width, height: mon.height});
            if (win) {
                let all = win.get_frame_rect();
                for (const actor of global.get_window_actors()) {
                    const w = actor.meta_window;
                    if (w.get_transient_for() === win && !w.minimized)
                        all = all.union(w.get_frame_rect());
                }
                const [hit, rect] = all.intersect(box);
                if (!hit || rect.width <= 0 || rect.height <= 0) {
                    if (this._brain === brain)
                        this._send({t: 'done', id, ok: false});
                    return;
                }
                box = rect;
            }
            // What Softfall shows over the window is no part of it. The drop moves all the time, so with it no two pictures were the same.
            const mine = [this._over, this._notes, this._orb, this._cursor, ...(this._sheets || [])].filter(Boolean);
            this._seeActive = (this._seeActive || 0) + 1;
            mine.forEach(a => a.set_opacity(0));
            const [content, scale] = await new Shell.Screenshot().screenshot_stage_to_content().finally(() => {
                this._seeActive = Math.max(0, (this._seeActive || 1) - 1);
                if (this._brain === brain && this._seeActive === 0) {
                    const current = [this._over, this._notes, this._orb, this._cursor, ...(this._sheets || [])].filter(Boolean);
                    current.forEach(a => a.set_opacity(255));
                }
            });
            if (this._brain !== brain || this._seeToken !== id) {
                if (this._brain === brain)
                    this._send({t: 'done', id, ok: false});
                return;
            }
            if (file) {
                const out = file.replace(null, false, Gio.FileCreateFlags.PRIVATE | Gio.FileCreateFlags.REPLACE_DESTINATION, null);
                wrote = true;
                await Shell.Screenshot.composite_to_stream(content.get_texture(), box.x * scale, box.y * scale,
                    box.width * scale, box.height * scale, scale, null, 0, 0, 1, out);
                out.close(null);
                if (this._brain !== brain || this._seeToken !== id) {
                    try {
                        file.delete(null);
                    } catch {}
                    if (this._brain === brain)
                        this._send({t: 'done', id, ok: false});
                    return;
                }
                ok = {x: box.x, y: box.y, w: box.width, h: box.height};
            } else {
                const out = Gio.MemoryOutputStream.new_resizable();
                await Shell.Screenshot.composite_to_stream(content.get_texture(), box.x * scale, box.y * scale,
                    box.width * scale, box.height * scale, scale, null, 0, 0, 1, out);
                out.close(null);
                if (this._brain !== brain || this._seeToken !== id) {
                    if (this._brain === brain)
                        this._send({t: 'done', id, ok: false});
                    return;
                }
                const data = out.steal_as_bytes().get_data();
                if (data && data.length)
                    ok = {x: box.x, y: box.y, w: box.width, h: box.height, png: GLib.base64_encode(data)};
            }
        } catch (e) {
            if (wrote && file) {
                try {
                    file.delete(null);
                } catch {}
            }
            console.error(`Softfall: ${e}`);
        }
        if (this._brain === brain)
            this._send({t: 'done', id, ok});
    }

    _open(id) {
        const app = Shell.AppSystem.get_default().lookup_app(id);
        if (app)
            app.activate();
        return !!app;
    }

    _key(names) {
        const syms = names.map(n => Clutter[`KEY_${n}`]);
        if (!syms.length || syms.some(k => k === undefined))
            return false;
        this._ownInput = now();
        // A requested Escape belongs to the app. Give Mutter a frame to
        // deliver it before restoring the user's shortcut to stop Softfall.
        if (this._escape && syms.length === 1 && syms[0] === Clutter.KEY_Escape) {
            this._grabEscape(false);
            this._later(16, () => this._grabEscape(STOPPABLE.includes(this._drop.state)));
        }
        const t = GLib.get_monotonic_time();
        for (const k of syms)
            this._keys.notify_keyval(t, k, Clutter.KeyState.PRESSED);
        for (const k of syms.reverse())
            this._keys.notify_keyval(t, k, Clutter.KeyState.RELEASED);
        return true;
    }

    _type(id, text) {
        if (this._typing)
            this._finishTyping(false);
        const targetWin = global.display.focus_window;
        if (!targetWin) {
            this._send({t: 'done', id, ok: false});
            return;
        }
        const chars = [...text];
        const job = this._typing = {id, targetWin, typed: 0};
        const step = () => {
            if (this._typing !== job)
                return;
            if (!this._keys || global.display.focus_window !== job.targetWin) {
                this._finishTyping(false);
                return;
            }
            for (const ch of chars.splice(0, 8)) {
                if (this._typing !== job || !this._keys || global.display.focus_window !== job.targetWin) {
                    this._finishTyping(false);
                    return;
                }
                this._ownInput = now();
                const sym = ch === '\n' ? Clutter.KEY_Return : ch === '\t' ? Clutter.KEY_Tab : Clutter.unicode_to_keysym(ch.codePointAt(0));
                const t = GLib.get_monotonic_time();
                this._keys.notify_keyval(t, sym, Clutter.KeyState.PRESSED);
                this._keys.notify_keyval(t, sym, Clutter.KeyState.RELEASED);
                job.typed++;
            }
            if (chars.length)
                this._laterAction(8, step);
            else
                this._finishTyping(true);
        };
        step();
    }

    // Borrow the pointer for an instant and put it back where the user left it.
    _at(x, y, act, ms) {
        const [px, py] = global.get_pointer();
        this._ownInput = now() + ms;
        // A new virtual pointer drops one axis of its first absolute motion, so send it twice.
        for (let i = 0; i < 2; i++)
            this._pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        this._laterAction(16, () => act());
        this._laterAction(ms, () => {
            this._ownInput = now();
            this._pointer?.notify_absolute_motion(GLib.get_monotonic_time(), px, py);
        });
    }

    _drag(x, y, x2, y2) {
        const steps = 20;
        const move = (a, b) => {
            this._ownInput = now() + 40;
            this._pointer?.notify_absolute_motion(GLib.get_monotonic_time(), a, b);
        };
        this._at(x, y, () => {
            if (!this._pointer)
                return;
            this._dragging = true;
            this._pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
            let i = 0;
            const tick = () => {
                if (!this._pointer || !this._dragging)
                    return;
                if (i++ < steps) {
                    const k = i / steps;
                    move(x + (x2 - x) * k, y + (y2 - y) * k);
                    this._laterAction(16, tick);
                } else {
                    this._dragging = false;
                    this._pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
                }
            };
            this._laterAction(60, tick);
        }, 560);
    }

    _click(x, y, times, button) {
        const which = button === 'right' ? Clutter.BUTTON_SECONDARY : Clutter.BUTTON_PRIMARY;
        this._at(x, y, () => {
            if (!this._pointer)
                return;
            for (let i = 0; i < times; i++) {
                for (const s of [Clutter.ButtonState.PRESSED, Clutter.ButtonState.RELEASED])
                    this._pointer.notify_button(GLib.get_monotonic_time(), which, s);
            }
        }, 60);
    }

    _scroll(id, x, y, dy) {
        if (this._scrolling) {
            const prev = this._scrolling;
            this._scrolling = null;
            if (prev.id !== undefined)
                this._send({t: 'done', id: prev.id, ok: false});
        }
        const steps = 18;
        const scroll = this._scrolling = {id};
        // The cursor leans the way the page goes.
        const cur = this._cursor;
        cur.ease({translation_y: Math.sign(dy) * 22, duration: 150, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => cur.ease({translation_y: 0, duration: 260, mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD})});
        // Fast at first, then slowing to a stop. No fling, so it lands where it was told to.
        const ease = i => 1 - (1 - i / steps) ** 3;
        const [px, py] = global.get_pointer();
        this._ownInput = now() + 16 + steps * 14 + 40;
        for (let i = 0; i < 2; i++)
            this._pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        this._laterAction(16, () => {
            let i = 0;
            const tick = () => {
                if (this._scrolling !== scroll)
                    return;
                if (!this._pointer || i++ >= steps) {
                    this._scrolling = null;
                    if (this._pointer) {
                        this._ownInput = now();
                        this._pointer.notify_absolute_motion(GLib.get_monotonic_time(), px, py);
                    }
                    if (scroll.id !== undefined)
                        this._send({t: 'done', id: scroll.id, ok: !!this._pointer});
                    return;
                }
                this._ownInput = now() + 40;
                this._pointer.notify_scroll_continuous(GLib.get_monotonic_time(), 0, dy * (ease(i) - ease(i - 1)),
                    Clutter.ScrollSource.CONTINUOUS, Clutter.ScrollFinishFlags.NONE);
                this._laterAction(12, tick);
            };
            tick();
        });
    }

    // ---- pipes

    _send(msg) {
        if (!this._brain)
            return;
        try {
            this._in.write_all(`${JSON.stringify(msg)}\n`, null);
        } catch {
            this.close();
        }
    }

    _read(stream, brain) {
        stream.read_line_async(GLib.PRIORITY_DEFAULT, null, (_, res) => {
            let line = null;
            try {
                [line] = stream.read_line_finish_utf8(res);
            } catch {}
            if (this._brain !== brain)
                return;
            if (line === null) {
                this.close();
                return;
            }
            try {
                this._handle(JSON.parse(line));
            } catch (e) {
                console.error(`Softfall: ${e}`);
            }
            this._read(stream, brain);
        });
    }

    _handle(m) {
        let ok = true;
        switch (m.t) {
        case 'state': this._setState(m.state); break;
        case 'level':
            this._drop.level = m.v;
            if (Math.abs(m.v - this._drop.shown) >= 0.02)
                this._wake();
            break;
        case 'heard': this._say(m.sure, 2600, m.maybe); break;
        case 'window': this._shine('x' in m ? m : null, m.read); break;
        case 'plan': this._drawPlan(m.items); break;
        case 'tick':
            this._drop.ticked = now();
            this._wake();
            break;
        case 'say': this._say(m.text, m.ms ?? 2600); break;
        case 'hold':
            this._holdMs = Math.max(1, m.ms);
            this._holdEnd = now() + m.ms;
            this._holdFrom = 0;
            this._holdExtendAt = 0;
            this._tapped = null;
            if (!('x' in m))
                this._goal = null;
            this._setState('hold');
            break;
        case 'hold_extend': this._extendHold(m.ms); break;
        case 'glide': this._glide(m); break;
        case 'open': ok = this._open(m.app); break;
        case 'focus': {
            const win = global.display.list_all_windows().find(w => w.get_id() === m.win);
            ok = !!win;
            win?.activate(global.get_current_time());
            break;
        }
        case 'secret':
            ok = [Clutter.InputContentPurpose.PASSWORD, Clutter.InputContentPurpose.PIN]
                .includes(Main.inputMethod.content_purpose);
            break;
        case 'see': this._see(m.id, m.file); return;
        case 'answer':
            this._requests.get(m.to)?.return_value(new GLib.Variant('(s)', [m.text]));
            this._requests.delete(m.to);
            return;
        case 'stop': this._cancelActions(); break;
        case 'orb': this._place(m.position); break;
        case 'key': ok = this._key(m.keys); break;
        case 'type': this._type(m.id, m.text); return;
        case 'click': this._click(m.x, m.y, m.times ?? 1, m.button); break;
        case 'drag': this._drag(m.x, m.y, m.x2, m.y2); break;
        case 'marks': this._drawMarks(m.items); break;
        case 'muted': this._muted = m.on; break;
        case 'scroll': this._scroll(m.id, m.x, m.y, m.dy); return;
        }
        if (m.id !== undefined)
            this._send({t: 'done', id: m.id, ok});
    }
}
