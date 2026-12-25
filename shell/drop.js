// The orb: a drop of light that turns into a cursor and back. The same as softfall/drop.py, for the GNOME Shell.
import Cairo from 'cairo';

// Its light in every state, and the deeper color it runs into.
const TINT = {
    listening: [[0.56, 0.85, 1.0], [0.18, 0.58, 0.90]],
    thinking: [[0.76, 0.70, 1.0], [0.50, 0.42, 0.95]],
    done: [[0.62, 0.95, 0.80], [0.16, 0.66, 0.48]],
    hold: [[1.0, 0.78, 0.42], [0.93, 0.55, 0.10]],
    paused: [[0.72, 0.74, 0.80], [0.42, 0.44, 0.52]],
    muted: [[0.60, 0.62, 0.68], [0.36, 0.38, 0.45]],
};
const ARROW = [[0, 0], [0, 21], [5.6, 15.6], [14.6, 15.2]];
const POINTS = 48;
const RESTING = ['listening', 'watching', 'muted'];
const NEAR = 64, REACH = 14, DWELL = 250;  // it stays while the pointer is this near, and takes clicks once the pointer rests on it

const far = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
export const colors = state => TINT[state] ?? TINT.listening;

// Places at even distances on a closed line.
const EDGE = (() => {
    const sides = ARROW.map((a, i) => [a, ARROW[(i + 1) % ARROW.length]]);
    const whole = sides.reduce((sum, [a, b]) => sum + far(a, b), 0);
    return Array.from({length: POINTS}, (_, i) => {
        let left = i / POINTS * whole, side = 0;
        while (left > far(...sides[side]) && side < sides.length - 1)
            left -= far(...sides[side++]);
        const [a, b] = sides[side], k = left / far(a, b);
        return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
    });
})();

// Round when sharp is 0, the cursor when it is 1. It ripples with the voice and leans the way it looks.
function outline(cr, {r, level, sharp, lean, way, t}, more = 0) {
    cr.newPath();
    const c = Math.cos(way), s = Math.sin(way);
    EDGE.forEach(([ax, ay], j) => {
        const a = -0.75 * Math.PI - j / POINTS * 2 * Math.PI;
        const out = (r + level * 5) * (1 + level * (0.12 * Math.sin(3 * a + 7 * t) + 0.06 * Math.sin(5 * a - 10 * t)) +
            (t ? 0.035 * Math.sin(2 * a + 1.6 * t) : 0)) + more;
        let u = out * Math.cos(a - way), v = out * Math.sin(a - way);
        [u, v] = [u * (1 + lean * (u > 0 ? 1.7 : 0.1)), v * (1 - lean * (u > 0 ? 0.28 : 0.11))];
        const x = u * c - v * s, y = u * s + v * c;
        cr.lineTo(x + (ax - x) * sharp, y + (ay - y) * sharp);
    });
    cr.closePath();
}

// trail holds earlier places from here, newest first. left is what remains of a countdown.
export function paint(cr, x, y, look) {
    const {r, tint: [light, deep], sharp, trail, turn, slash, tick, left} = look;
    cr.save();
    cr.translate(x, y);
    cr.setLineCap(Cairo.LineCap.ROUND);
    cr.setLineJoin(Cairo.LineJoin.ROUND);
    const ox = 4 * sharp, oy = 6 * sharp;
    let before = [ox, oy];
    trail.forEach(([px, py], i) => {
        const k = 1 - (i + 1) / (trail.length + 1);
        cr.moveTo(...before);
        before = [px + ox, py + oy];
        cr.lineTo(...before);
        cr.setLineWidth(9 * k);
        cr.setSourceRGBA(...light, 0.34 * k);
        cr.stroke();
    });
    if (sharp < 0.98) {
        for (const [more, alpha] of [[8, 0.13], [4, 0.24]]) {
            outline(cr, look, more);
            cr.setSourceRGBA(...light, alpha * (1 - sharp));
            cr.fill();
        }
    }
    cr.translate(0.8, 1.8);
    outline(cr, look, 1.2);
    cr.setSourceRGBA(0.03, 0.08, 0.16, 0.30);
    cr.fill();
    cr.translate(-0.8, -1.8);
    outline(cr, look);
    const shine = new Cairo.LinearGradient(-r, -r, r + 2, r + 5);
    shine.addColorStopRGBA(0, ...light.map(v => v + (1 - v) * 0.85), 1);
    shine.addColorStopRGBA(0.45, ...light, 1);
    shine.addColorStopRGBA(1, ...deep, 1);
    cr.setSource(shine);
    cr.fillPreserve();
    cr.setSourceRGBA(1, 1, 1, 0.95);
    cr.setLineWidth(1.5);
    cr.stroke();
    if (turn !== null) {
        cr.newPath();
        cr.arc(0, 0, r + 5.5, turn, turn + 1.5);
        cr.setSourceRGBA(...light, 0.85);
        cr.setLineWidth(1.8);
        cr.stroke();
    }
    if (left !== null) {
        cr.newPath();
        cr.arc(0, 0, r + 7, -Math.PI / 2, -Math.PI / 2 + left * 2 * Math.PI);
        cr.setSourceRGBA(...deep, 1);
        cr.setLineWidth(3);
        cr.stroke();
    }
    if (slash) {
        const d = r * 0.85;
        for (const [width, color] of [[4.6, [0.07, 0.08, 0.11]], [2, [0.95, 0.96, 0.98]]]) {
            cr.moveTo(-d, -d);
            cr.lineTo(d, d);
            cr.setSourceRGBA(...color, 1);
            cr.setLineWidth(width);
            cr.stroke();
        }
    }
    if (tick > 0) {
        const k = r / 10;
        cr.moveTo(-4.5 * k, 0.3 * k);
        cr.lineTo(-1.2 * k, 3.6 * k);
        cr.lineTo(5 * k, -3.4 * k);
        cr.setSourceRGBA(0.04, 0.23, 0.17, tick);
        cr.setLineWidth(2.4);
        cr.stroke();
    }
    cr.restore();
}

// Where the drop is and what it looks like, from one picture to the next. Times are in milliseconds.
// At home it rests beside the pointer, or at a fixed place. For a step it leaves as the traveller, and comes back after.
export class Motion {
    constructor() {
        Object.assign(this, {
            state: 'listening', level: 0, shown: 0, still: false, fixed: true, home: [0, 0], want: null,
            chasing: false, frozen: false, over: null, armed: false, r: 6.2, tint: colors('listening'), lean: 0, way: 0,
            away: false, at: [0, 0], sharp: 0, path: null, leave: 0, trail: [], light: null, ticked: -1e9, calm: 0, last: 0,
        });
    }

    get resting() {
        return RESTING.includes(this.state);
    }

    setState(state, now) {
        if (state !== this.state)
            this.calm = now;
        this.state = state;
        if (this.resting) {
            this.light = null;
            this.leave = now + (now - this.ticked < 200 ? 750 : 400);
        }
    }

    // The pointer is here, and want is where the drop would rest beside it.
    point(x, y, want, now) {
        this.want = want;
        const d = far([x, y], this.home);
        if (d > NEAR && !this.frozen)
            this.chasing = true;
        if (d > REACH + (this.armed ? 4 : 0)) {
            this.over = null;
            this.armed = false;
        } else if (this.over === null && !this.chasing) {
            this.over = now;
        }
    }

    // Travel to the target. The way bends up a little.
    go(x, y, ms, now) {
        const from = this.away ? this.at : this.home;
        this.away = true;
        this.at = from;
        this.path = {from, to: [x, y], now, ms: Math.max(ms, 1), bend: Math.min(24, far(from, [x, y]) * 0.06)};
        this.trail = [];
    }

    // One picture further. True while something still moves.
    step(now) {
        const dt = Math.min(100, Math.max(0, now - this.last)) / 1000;
        this.last = now;
        const toward = (a, b, speed) => a + (b - a) * (this.still ? 1 : 1 - Math.exp(-dt * speed));
        this.shown += (this.level - this.shown) * 0.22;
        const ticking = now - this.ticked < 760;
        if (!this.fixed && this.want && this.chasing && !this.frozen) {
            this.home = this.home.map((v, i) => toward(v, this.want[i], 13));
            if (far(this.home, this.want) < 0.4) {
                this.home = this.want;
                this.chasing = false;
            }
        }
        if (this.over !== null && !this.armed && now - this.over > DWELL)
            this.armed = true;
        let back = false;
        const leaves = () => {
            this.trail = this.still ? [] : [this.at, ...this.trail].slice(0, 6);
        };
        if (this.path) {
            const {from, to, now: begin, ms, bend} = this.path;
            const k = this.still ? 1 : Math.min(1, (now - begin) / ms), eased = 1 - (1 - k) ** 3;
            leaves();
            this.at = [from[0] + (to[0] - from[0]) * eased, from[1] + (to[1] - from[1]) * eased - Math.sin(Math.PI * eased) * bend];
            if (k >= 1)
                this.path = null;
        } else if (this.away && this.resting && now > this.leave && !ticking) {
            back = true;
            leaves();
            this.at = this.at.map((v, i) => toward(v, this.home[i], 6));
            if (far(this.at, this.home) < 1.5) {
                this.away = false;
                this.trail = [];
            }
        } else {
            this.trail.pop();
        }
        const thinks = this.state === 'thinking' && !!this.light;
        this.sharp = toward(this.sharp, !this.away || ticking || back || this.state === 'thinking' ? 0 : 1, 18);
        const here = this.away ? this.at : this.home;
        this.lean = toward(this.lean, thinks ? Math.min(1, far(here, this.light) / 60) : 0, 9);
        if (thinks)
            this.way = Math.atan2(this.light[1] - here[1], this.light[0] - here[0]);
        const quiet = this.resting && this.level < 0.05 && now - this.calm > 8000;
        if (this.level >= 0.05)
            this.calm = now;
        const size = this.fixed && !this.away ? 11 : this.armed || ticking ? 10 : quiet ? 4 : this.resting ? 6.2 : 8;
        this.r = toward(this.r, size, 12);
        const aim = colors(ticking ? 'done' : this.state);
        this.tint = this.tint.map((c, i) => c.map((v, j) => toward(v, aim[i][j], 12)));
        return !this.resting || this.away || this.chasing && !this.fixed || ticking || this.trail.length > 0 || this.over !== null && !this.armed ||
            Math.abs(this.level - this.shown) >= 0.02 || Math.abs(this.r - size) > 0.1 || Math.abs(this.sharp) > 0.02 || Math.abs(this.lean) > 0.02 ||
            this.tint.some((c, i) => c.some((v, j) => Math.abs(v - aim[i][j]) > 0.01));
    }

    // The trail from here, no longer than the picture has room for.
    _short() {
        const out = [];
        for (const [x, y] of this.trail) {
            const dx = x - this.at[0], dy = y - this.at[1], long = Math.hypot(dx, dy);
            if (long > 84)
                return [...out, [dx * 84 / long, dy * 84 / long]];
            out.push([dx, dy]);
        }
        return out;
    }

    // What paint() needs. The one at a fixed place stays there while the other one is away.
    look(now, away, left) {
        const one = away === this.away, k = now - this.ticked, s = now / 1000;
        return {
            r: (one ? this.r : 11) + (this.still || away && this.sharp > 0.5 ? 0 : Math.sin(s * 1.7) * 0.35),
            tint: this.tint, level: this.shown * (away ? 1 - this.sharp : 1), sharp: away ? this.sharp : 0, lean: one ? this.lean : 0,
            way: this.way, t: this.still ? 0 : s % 1000, trail: away ? this._short() : [],
            turn: this.state === 'watching' && !away ? (this.still ? -Math.PI / 2 : s * 1.4) : null, slash: this.state === 'muted' && !away,
            tick: one ? Math.max(0, Math.min(1, k / 160, (760 - k) / 200)) : 0, left,
        };
    }
}
