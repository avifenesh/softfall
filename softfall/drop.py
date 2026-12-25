"""The orb: a drop of light that turns into a cursor and back. Plain drawing, shared by the overlay and the settings window."""

import math

import cairo

# Its light in every state, and the deeper color it runs into.
TINT = {
    "listening": ((0.56, 0.85, 1.0), (0.18, 0.58, 0.90)), "thinking": ((0.76, 0.70, 1.0), (0.50, 0.42, 0.95)), "done": ((0.62, 0.95, 0.80), (0.16, 0.66, 0.48)),
    "hold": ((1.0, 0.78, 0.42), (0.93, 0.55, 0.10)), "paused": ((0.72, 0.74, 0.80), (0.42, 0.44, 0.52)), "muted": ((0.60, 0.62, 0.68), (0.36, 0.38, 0.45)),
}
ARROW = ((0, 0), (0, 21), (5.6, 15.6), (14.6, 15.2))
POINTS = 48


def along(corners, count):
    """Places at even distances on a closed line."""
    sides = [(a, b, math.dist(a, b)) for a, b in zip(corners, (*corners[1:], corners[0]))]
    whole, out = sum(s[2] for s in sides), []
    for i in range(count):
        far = i / count * whole
        side = 0
        while far > sides[side][2] and side < len(sides) - 1:
            far -= sides[side][2]
            side += 1
        a, b, long = sides[side]
        out.append((a[0] + (b[0] - a[0]) * far / long, a[1] + (b[1] - a[1]) * far / long))
    return out


EDGE = along(ARROW, POINTS)


def mix(a, b, k):
    return tuple(x + (y - x) * k for x, y in zip(a, b))


def colors(state):
    return TINT.get(state, TINT["listening"])


def outline(cr, r, level, sharp, lean, way, t, more=0.0):
    """Round when sharp is 0, the cursor when it is 1. It ripples with the voice and leans the way it looks."""
    cr.new_path()
    for j, (ax, ay) in enumerate(EDGE):
        a = -0.75 * math.pi - j / POINTS * 2 * math.pi
        far = (r + level * 5) * (1 + level * (0.12 * math.sin(3 * a + 7 * t) + 0.06 * math.sin(5 * a - 10 * t)) + (0.035 * math.sin(2 * a + 1.6 * t) if t else 0)) + more
        u, v = far * math.cos(a - way), far * math.sin(a - way)
        u, v = u * (1 + lean * (1.7 if u > 0 else 0.1)), v * (1 - lean * (0.28 if u > 0 else 0.11))
        x, y = u * math.cos(way) - v * math.sin(way), u * math.sin(way) + v * math.cos(way)
        cr.line_to(x + (ax - x) * sharp, y + (ay - y) * sharp)
    cr.close_path()


def paint(cr, x, y, r, tint, level=0.0, sharp=0.0, lean=0.0, way=0.0, t=0.0, trail=(), turn=None, slash=False, tick=0.0, left=None):
    """t is the time in seconds, or 0 to keep still. trail holds earlier places, newest first. left is what remains of a countdown."""
    light, deep = tint
    cr.save()
    cr.translate(x, y)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    ox, oy = 4 * sharp, 6 * sharp
    before = (ox, oy)
    for i, (px, py) in enumerate(trail):
        k = 1 - (i + 1) / (len(trail) + 1)
        cr.move_to(*before)
        before = (px - x + ox, py - y + oy)
        cr.line_to(*before)
        cr.set_line_width(9 * k)
        cr.set_source_rgba(*light, 0.34 * k)
        cr.stroke()
    body = (r, level, sharp, lean, way, t)
    for more, alpha in ((8, 0.13), (4, 0.24)):
        if sharp < 0.98:
            outline(cr, *body, more)
            cr.set_source_rgba(*light, alpha * (1 - sharp))
            cr.fill()
    cr.translate(0.8, 1.8)
    outline(cr, *body, 1.2)
    cr.set_source_rgba(0.03, 0.08, 0.16, 0.30)
    cr.fill()
    cr.translate(-0.8, -1.8)
    outline(cr, *body)
    shine = cairo.LinearGradient(-r, -r, r + 2, r + 5)
    shine.add_color_stop_rgb(0, *mix(light, (1, 1, 1), 0.85))
    shine.add_color_stop_rgb(0.45, *light)
    shine.add_color_stop_rgb(1, *deep)
    cr.set_source(shine)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.95)
    cr.set_line_width(1.5)
    cr.stroke()
    if turn is not None:
        cr.new_path()
        cr.arc(0, 0, r + 5.5, turn, turn + 1.5)
        cr.set_source_rgba(*light, 0.85)
        cr.set_line_width(1.8)
        cr.stroke()
    if left is not None:
        cr.new_path()
        cr.arc(0, 0, r + 7, -math.pi / 2, -math.pi / 2 + left * 2 * math.pi)
        cr.set_source_rgba(*deep, 1)
        cr.set_line_width(3)
        cr.stroke()
    if slash:
        d = r * 0.85
        for width, color in ((4.6, (0.07, 0.08, 0.11)), (2, (0.95, 0.96, 0.98))):
            cr.move_to(-d, -d)
            cr.line_to(d, d)
            cr.set_source_rgb(*color)
            cr.set_line_width(width)
            cr.stroke()
    if tick > 0:
        k = r / 10
        cr.move_to(-4.5 * k, 0.3 * k)
        cr.line_to(-1.2 * k, 3.6 * k)
        cr.line_to(5 * k, -3.4 * k)
        cr.set_source_rgba(0.04, 0.23, 0.17, tick)
        cr.set_line_width(2.4)
        cr.stroke()
    cr.restore()


class Motion:
    """Where the drop is and what it looks like, from one picture to the next. Knows nothing about windows or toolkits.

    At home it rests beside the pointer, or at a fixed place. For a step it leaves as the traveller, and comes back after.
    """

    NEAR, REACH, DWELL = 64, 14, 0.25  # it stays while the pointer is this near, and takes clicks once the pointer rests on it

    def __init__(self):
        self.state, self.level, self.shown, self.still = "listening", 0.0, 0.0, False
        self.fixed = True  # a place of its own on the screen
        self.home, self.pointer, self.want = (0.0, 0.0), None, None
        self.chasing, self.frozen, self.over, self.armed = False, False, None, False
        self.r, self.tint, self.lean, self.way = 6.2, colors("listening"), 0.0, 0.0
        self.away, self.at, self.sharp, self.path, self.leave, self.trail = False, (0.0, 0.0), 0.0, None, 0.0, []
        self.light, self.ticked, self.calm, self.last = None, -9.0, 0.0, 0.0

    RESTING = ("listening", "watching", "muted")

    def resting(self):
        return self.state in self.RESTING

    def set_state(self, state, now):
        if state != self.state:
            self.calm = now
        self.state = state
        if self.resting():
            self.light = None
            self.leave = now + (0.75 if now - self.ticked < 0.2 else 0.4)

    def point(self, x, y, want, now):
        """The pointer is here, and want is where the drop would rest beside it."""
        self.pointer, self.want = (x, y), want
        far = math.dist((x, y), self.home)
        if far > self.NEAR and not self.frozen:
            self.chasing = True
        if far > self.REACH + (4 if self.armed else 0):
            self.over, self.armed = None, False
        elif self.over is None and not self.chasing:
            self.over = now

    def go(self, x, y, ms, now):
        """Travel to the target. The way bends up a little."""
        start = self.at if self.away else self.home
        self.away, self.at = True, start
        self.path = (start, (x, y), now, max(ms, 1) / 1000, min(24, math.dist(start, (x, y)) * 0.06))
        self.trail = []

    def step(self, now):
        """One picture further. True while something still moves."""
        dt, self.last = min(0.1, max(0.0, now - self.last)), now

        def toward(a, b, speed):
            k = 1 if self.still else 1 - math.exp(-dt * speed)
            return a + (b - a) * k

        self.shown += (self.level - self.shown) * 0.22
        ticking = now - self.ticked < 0.76
        if not self.fixed and self.want and self.chasing and not self.frozen:
            self.home = tuple(toward(a, b, 13) for a, b in zip(self.home, self.want))
            if math.dist(self.home, self.want) < 0.4:
                self.home, self.chasing = self.want, False
        if self.over is not None and not self.armed and now - self.over > self.DWELL:
            self.armed = True
        back = False
        if self.path:
            (x0, y0), (x1, y1), begin, long, bend = self.path
            k = 1 if self.still else min(1.0, (now - begin) / long)
            eased = 1 - (1 - k) ** 3
            self.trail = [] if self.still else [self.at, *self.trail][:6]
            self.at = x0 + (x1 - x0) * eased, y0 + (y1 - y0) * eased - math.sin(math.pi * eased) * bend
            if k >= 1:
                self.path = None
        elif self.away and self.resting() and now > self.leave and not ticking:
            back = True
            self.trail = [] if self.still else [self.at, *self.trail][:6]
            self.at = tuple(toward(a, b, 6) for a, b in zip(self.at, self.home))
            if math.dist(self.at, self.home) < 1.5:
                self.away, self.trail = False, []
        elif self.trail:
            self.trail.pop()
        thinks = self.state == "thinking"
        self.sharp = toward(self.sharp, 0 if not self.away or ticking or back or thinks else 1, 18)
        here = self.at if self.away else self.home
        far = math.dist(here, self.light) if self.light else 0
        self.lean = toward(self.lean, min(1.0, far / 60) if thinks and self.light else 0.0, 9)
        if thinks and self.light:
            self.way = math.atan2(self.light[1] - here[1], self.light[0] - here[0])
        quiet = self.resting() and self.level < 0.05 and now - self.calm > 8
        if self.level >= 0.05:
            self.calm = now
        size = 11 if self.fixed and not self.away else 10 if self.armed or ticking else 6.2 if self.resting() and not quiet else 4 if quiet else 8
        self.r = toward(self.r, size, 12)
        aim = colors("done" if ticking else self.state)
        self.tint = tuple(tuple(toward(a, b, 12) for a, b in zip(c, d)) for c, d in zip(self.tint, aim))
        return bool(not self.resting() or self.away or self.chasing and not self.fixed or ticking or self.trail or self.over is not None and not self.armed or abs(self.level - self.shown) >= 0.02
                    or abs(self.r - size) > 0.1 or abs(self.sharp) > 0.02 or abs(self.lean) > 0.02 or any(abs(a - b) > 0.01 for c, d in zip(self.tint, aim) for a, b in zip(c, d)))

    def short(self):
        """The trail, no longer than the picture has room for."""
        out = []
        for x, y in self.trail:
            dx, dy = x - self.at[0], y - self.at[1]
            if (long := math.hypot(dx, dy)) > 84:
                return [*out, (self.at[0] + dx * 84 / long, self.at[1] + dy * 84 / long)]
            out.append((x, y))
        return out

    def look(self, now, away=False, left=None):
        """What paint() needs besides the place. The one at a fixed place stays there while the other one is away."""
        kind, one = self.state, away == self.away
        k = now - self.ticked
        return {
            "r": (self.r if one else 11) + (0 if self.still or away and self.sharp > 0.5 else math.sin(now * 1.7) * 0.35), "tint": self.tint, "level": self.shown * (1 - self.sharp if away else 1),
            "sharp": self.sharp if away else 0.0, "lean": self.lean if one else 0.0, "way": self.way, "t": 0.0 if self.still else now % 1000, "trail": self.short() if away else (),
            "turn": (-math.pi / 2 if self.still else now * 1.4) if kind == "watching" and not away else None, "slash": kind == "muted" and not away,
            "tick": max(0.0, min(1.0, k / 0.16, (0.76 - k) / 0.2)) if one else 0.0, "left": left,
        }
