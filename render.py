"""Renders a Pele tree as WFF elements, for one given combination of settings."""
import math, re, struct
from dataclasses import dataclass, replace
from fonts import font_metrics
from pele import INHERITED, inside, length
from tree import E, group

TIME = {'hour24': '[HOUR_0_23]', 'min': '[MINUTE]', 'sec': '[SECOND]', 'sec.deg': '([SECOND] * 6)'}
HANDS = {'HourHand': '[HOUR_0_11_MINUTE] * {:g}|12', 'MinuteHand': '[MINUTE] * {:g}|60', 'SweepMinuteHand': '[MINUTE_SECOND] * {:g}|60',
         'SecondHand': '[SECOND] * {:g}|60', 'SweepSecondHand': '[SECOND_MILLISECOND] * {:g}|60'}
STRFTIME = {'m': '[MONTH_Z]', 'd': '[DAY_Z]', 'e': '[DAY]', 'b': '[MONTH_S]', 'M': '[MINUTE_Z]', 'S': '[SECOND_Z]', 'H': '[HOUR_0_23_Z]',
            'I': '[HOUR_1_12_Z]', 'p': '[AMPM_STRING]', 'a': '[DAY_OF_WEEK_S]', 'T': 'H:M:S', 'R': 'H:M'}
WIDTH = {'[DAY_OF_WEEK_S]': 4, '[MONTH_S]': 5, '[AMPM_STRING]': 6, '[TIMEZONE_ABB]': 5}
CLOCK = ('time-text', 'hour-text', 'minute-text', 'second-text')
ANIMATED = {'opacity', 'display', 'fill', 'r', 'x', 'y', 'width', 'height', 'rx', 'ry', 'arc-width', 'fill-opacity', 'start-angle', 'sweep-angle', 'font-size'}
# Touching a small dial of the Chronograph starts Google's stopwatch. A WFF face cannot keep a start time: open the Clock app.
LAUNCH = dict.fromkeys(('time-hour-subdial', 'time-minute-subdial', 'time-second-subdial'), 'com.google.android.deskclock')
SKIP = {'animate', 'transform', 'animateTransform', 'set', 'gradientArc', 'line', 'textArea'}
# Parts of complications with no WFF equivalent, or only used by Google's editor.
COMP_SKIP = {'widget-version', 'backdrop', 'single-complication-bg', 'range-arc', 'ticked-progress-bar', 'segments', 'sub-progress-arc',
             'progress-arc-overlap', 'highlight', 'tap-region', 'split-effect-indicator-background', 'zero-disappear', 'text-min-max',
             'text-min-max-aod', 'image-background-circle'}


def compose(m, cx, cy, a):
    """m ∘ rotation by a degrees around (cx, cy); m = (angle, tx, ty)."""
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    tx, ty = cx - c * cx + s * cy, cy - s * cx - c * cy
    x, y = apply(m, tx, ty)
    return ((m[0] + a) % 360, x, y)


def apply(m, x, y):
    c, s = math.cos(math.radians(m[0])), math.sin(math.radians(m[0]))
    return c * x - s * y + m[1], s * x + c * y + m[2]


@dataclass(frozen=True)
class Ctx:
    x: float
    y: float
    w: float
    h: float
    amb: bool = False
    m: tuple = (0, 0, 0)
    alpha: float = 1
    after: tuple = (0, 0)      # end of the previous element, for "$"
    dyn: tuple = ()            # movements of the ancestors, to replay inside a complication


def png_size(path): return struct.unpack('>II', path.read_bytes()[16:24])


class Renderer:
    """Port provides image(), font(), string(), static(), skipped, assets and face."""

    def __init__(self, port, canvas):
        self.p, self.canvas = port, canvas
        self.found, self.comp = {}, None

    # ---- styles and geometry ----------------------------------------------
    @staticmethod
    def style(n, amb):
        """Style after the "to active" or "to ambient" transitions, including those inherited from ancestors."""
        if amb in n.states: return n.states[amb]
        out = dict(n.style)
        if n.parent and hasattr(n.parent, 'states'):
            up = Renderer.style(n.parent, amb)
            out.update({p: up[p] for p in INHERITED if p in up and p not in n.own})
        for a in n.kids:
            begin = a.style.get('begin', '') if a.tag == 'animate' else ''
            name, to = a.attrs.get('attributeName'), a.style.get('to')
            if name in ANIMATED and to is not None and ';' not in begin and begin.startswith('toAmbient' if amb else 'toInteractive'):
                out[name] = to
        n.states[amb] = out
        return out

    def alpha(self, n, amb):
        s = self.style(n, amb)
        if s.get('display') in ('none', 'discard'): return 0
        return max(0, min(1, float(s.get('opacity', 1)))) * min(1, float(s.get('brightness', 1)))

    def hidden(self, n):
        return n.style.get('display') == 'discard' or not (self.alpha(n, False) or self.alpha(n, True))

    @staticmethod
    def place(s, c, size=None):
        w = length(s['width'], c.w) if 'width' in s else (size[0] if size else c.w)
        h = length(s['height'], c.h) if 'height' in s else (size[1] if size else c.h)
        x, y = c.x + length(s.get('x', 0), c.w, c.after[0]), c.y + length(s.get('y', 0), c.h, c.after[1])
        v, _, hz = s.get('anchor', 'top-left').partition('-')
        return x - {'middle': w / 2, 'right': w}.get(hz, 0), y - {'center': h / 2, 'bottom': h}.get(v, 0), w, h

    def part(self, tag, n, c, box, alpha, *kids, sub=0, pad=0, **attrs):
        """WFF part: the frame uses integers, the exact position is carried by the content and the pivot."""
        x, y, w, h = box
        cx, cy = apply(c.m, x + w / 2, y + h / 2)
        if pad is None: W, H = max(1, round(w)), max(1, round(h)); X, Y = round(cx - W / 2), round(cy - H / 2)
        else: W, H = math.ceil(w) + 2 + 2 * pad, math.ceil(h) + 2 + 2 * pad; X, Y = math.floor(cx - W / 2 + .5), math.floor(cy - H / 2 + .5)
        a = round(255 * max(0, min(1, alpha)))
        rot = {'pivotX': (cx - X) / W, 'pivotY': (cy - Y) / H, 'angle': float(round(c.m[0], 3))} if c.m[0] % 360 else {}
        kids = [k(cx - w / 2 - X, cy - h / 2 - Y) if callable(k) else k for k in kids]
        return [E(tag, {'x': X, 'y': Y, 'width': W, 'height': H, 'alpha': None if a == 255 else a, **rot, **attrs}, *kids, key=(n.ord, sub))]

    def move(self, key, kids, step):
        """Animated group: ('rot', x, y, expression) or ('move', ex, ey), in absolute coordinates."""
        if not kids: return []
        if step[0] == 'rot':
            return [group(self.canvas, E('Transform', {'target': 'angle', 'value': step[3]}), *kids, key=key,
                          pivotX=float(step[1] / self.canvas[0]), pivotY=float(step[2] / self.canvas[1]))]
        tr = [E('Transform', {'target': t, 'value': e}) for t, e in zip('xy', step[1:]) if e != '0']
        return [group(self.canvas, *tr, *kids, key=key)]

    def expr(self, text):
        text = re.sub(r'getDataBinding\([`"\']time\.([\w.]+)[`"\'],\s*0\)', lambda m: TIME.get(m[1], '[?]'), text)
        return None if 'getDataBinding' in text or '?]' in text or '`' in text or not re.search(r'\[', text) else ' '.join(text.split())

    def transforms(self, n):
        return {k.attrs['attributeName']: e for k in n.kids if k.tag == 'transform' and k.style.get('begin') != 'custom'
                and (e := self.expr(k.attrs.get('expression', '')))}

    # ---- traversal --------------------------------------------------------
    def node(self, n, c):
        kind = n.attrs.get('#widget', n.tag)
        if n.id in LAUNCH and not c.amb: return self.launch(n, self.style(n, False), c)
        if n.tag in SKIP or self.hidden(n): return []
        if self.comp and n.id in COMP_SKIP: return []
        s = self.style(n, c.amb)
        if kind in ('ComplicationArc', 'ComplicationBulb', 'ComplicationLinear') and not self.comp:
            self.found[int(n.id.rsplit('-', 1)[1])] = (n, c); return []
        if kind == 'Pills': return self.p.pills(n)
        c = replace(c, alpha=c.alpha * self.alpha(n, c.amb))
        leaf = getattr(self, 'do_' + n.tag, None)
        if leaf and '#widget' not in n.attrs: return leaf(n, s, c)
        if kind in HANDS: return self.hand(n, s, c, kind)
        if n.tag == 'g': return self.kids(n, self.svg_transform(n.attrs.get('transform', ''), c))
        if n.tag not in ('section', 'svg', 'WatchView', 'Clock', 'DateText') and '#widget' not in n.attrs:
            self.p.skipped.add(n.tag); return []
        x, y, w, h = self.place(s, c)
        px, py = x + length(s.get('px', 0), w), y + length(s.get('py', 0), h)
        steps, tr = [], self.transforms(n)
        if 'x' in tr or 'y' in tr:
            ex, ey, a = tr.get('x', '0'), tr.get('y', '0'), math.radians(c.m[0])
            co, si = round(math.cos(a), 5), round(math.sin(a), 5)
            steps.append(('move', f'{co:g} * ({ex}) - {si:g} * ({ey})', f'{si:g} * ({ex}) + {co:g} * ({ey})') if c.m[0] else ('move', ex, ey))
        if 'angle' in tr: steps.append(('rot', *apply(c.m, px, py), tr['angle']))
        if self.comp and n.id == 'progress-indicator' and self.comp['ratio']:
            k = self.comp; steps.append(('rot', *apply(c.m, px, py), f"{k['start']:g} + {k['sweep']:g} * {k['ratio']}"))
        m = compose(c.m, px, py, float(s['angle'])) if float(s.get('angle', 0)) and 'angle' not in tr else c.m
        return self.wrap(n, replace(c, x=x, y=y, w=w, h=h, m=m), steps)

    def wrap(self, n, c, steps):
        out = self.kids(n, replace(c, dyn=c.dyn + tuple(steps)))
        for i, s in enumerate(reversed(steps)): out = self.move((n.ord, i), out, s)
        return out

    def kids(self, n, c):
        out, after = [], (0, 0)
        for k in n.kids:
            out += self.node(k, replace(c, after=after))
            if k.style.get('display') != 'discard' and k.tag not in SKIP:
                x, y, w, h = self.place(k.style, replace(c, after=after)); after = (x + w - c.x, y + h - c.y)
        return out

    def svg_transform(self, text, c):
        for op, args in re.findall(r'(\w+)\(([^)]*)\)', text):
            v = [a.strip() for a in args.split(',')]
            if op == 'translate': c = replace(c, x=c.x + length(v[0], c.w), y=c.y + length(v[1], c.h))
            elif op == 'rotate': c = replace(c, m=compose(c.m, c.x, c.y, float(v[0])))
        return c

    def hand(self, n, s, c, kind):
        x, y, w, h = self.place(s, c)
        px, py = x + length(s.get('px', 0), w), y + length(s.get('py', 0), h)
        zero, turn = float(s.get('Hand.zero-angle', 0)), float(s.get('Hand.max-angle', 360))
        leaves = [k for k in n.walk() if k.tag in ('image', 'rect', 'circle', 'path', 'text', 'arc') and not self.hidden(k)]
        if not kind.startswith('Sweep') and [k.tag for k in leaves] == ['image'] and (zero, turn, c.m[0], c.dyn) == (0, 360, 0, ()):
            img = leaves[0]; i = self.style(img, c.amb); a = c.alpha * self.alpha(img, c.amb)
            for up in (img.parent, img.parent.parent):
                if up is n: break
                a *= self.alpha(up, c.amb)
            left, top, iw, ih = self.place(i, Ctx(0, 0, 0, 0)); a = round(255 * a)
            hand = E(kind, {'resource': self.p.image(i['href']), 'x': round(x + left), 'y': round(y + top), 'width': round(iw), 'height': round(ih),
                            'pivotX': round(-left / iw, 4), 'pivotY': round(-top / ih, 4), 'tintColor': i['fill'], 'alpha': None if a == 255 else a}, key=(img.ord, 0))
            return [E('AnalogClock', {'x': 0, 'y': 0, 'width': self.canvas[0], 'height': self.canvas[1]}, hand, key=(n.ord, 0))]
        rate, _, span = HANDS[kind].partition('|')
        e = rate.format(turn / float(span)) + (f' + {zero:g}' if zero else '')
        return self.wrap(n, replace(c, x=x, y=y, w=w, h=h), [('rot', *apply(c.m, px, py), e)])

    # ---- shapes -----------------------------------------------------------
    @staticmethod
    def fill(s): return s.get('fill', 'black')

    @staticmethod
    def opacity(s, c): return c.alpha * min(1, float(s.get('fill-opacity', 1)))

    def do_image(self, n, s, c):
        if self.comp and 'comp-image' in n.classes: return self.comp_image(n, s, c)
        if 'href' not in s: return []
        name = self.p.image(s['href'])
        box = self.place(s, c, png_size(self.p.images[name]))
        if box[2] <= 0 or box[3] <= 0: return []
        picture = E('Image', {'resource': name})
        if n.id == 'art-work':  # Google downloads artworks; let the user choose pictures, a tap shows the next one
            picture = E('Photos', {'source': '[CONFIGURATION.artwork]', 'defaultImageResource': name, 'change': 'TAP', 'width': round(box[2]), 'height': round(box[3])})
        return self.part('PartImage', n, c, box, self.opacity(s, c), picture, pad=None, tintColor=s.get('fill'))

    def do_rect(self, n, s, c):
        x, y, w, h = box = self.place({**s, 'anchor': 'top-left'}, c)  # Pele does not anchor rectangles
        if w <= 0 or h <= 0 or not {'width', 'height'} <= s.keys(): return []  # as in SVG, no size means nothing is drawn
        rx = length(s.get('rx', s.get('ry', 0)), w); ry = length(s.get('ry', s.get('rx', 0)), h)
        rx, ry = min(rx, w / 2), min(ry, h / 2)
        fill = E('Fill', {'color': self.fill(s)})
        return self.part('PartDraw', n, c, box, self.opacity(s, c), lambda ox, oy: E(
            'RoundRectangle', {'x': ox, 'y': oy, 'width': w, 'height': h, 'cornerRadiusX': rx, 'cornerRadiusY': ry}, fill) if rx
            else E('Rectangle', {'x': ox, 'y': oy, 'width': w, 'height': h}, fill))

    def do_gradientRect(self, n, s, c):
        """Chronograph: a black veil three times as tall as the screen, opaque over its first third, which slides over
        the dial to darken it in ambient mode. Only its two rest positions matter: over the screen, or above it."""
        if length(s.get('y', 0), c.h) <= -c.h: return []
        return self.do_rect(n, {**s, 'fill': s.get('gradient-color1', 'black'), 'x': '0', 'y': '0', 'width': '100%', 'height': '100%'}, c)

    def do_circle(self, n, s, c):
        r = length(s.get('r', 0), c.w)
        if r <= 0: return []
        cx = c.x + length(s.get('cx', 0), c.w) + length(s.get('x', 0), c.w); cy = c.y + length(s.get('cy', 0), c.h) + length(s.get('y', 0), c.h)
        return self.part('PartDraw', n, c, (cx - r, cy - r, 2 * r, 2 * r), self.opacity(s, c),
                         lambda ox, oy: E('Ellipse', {'x': ox, 'y': oy, 'width': 2 * r, 'height': 2 * r}, E('Fill', {'color': self.fill(s)})))

    def do_arc(self, n, s, c):
        x, y, w, h = self.place(s, c)
        thick = length(s.get('arc-width', 0), w)
        if thick <= 0 or w <= 0: return []
        shift = {'center': 0, 'outside': thick / 2}.get(s.get('arc-alignment'), -thick / 2)
        d = w + 2 * shift
        start, sweep = float(s.get('start-angle', 0)), float(s.get('sweep-angle', 360))
        tr, moving = [], self.transforms(n).get('sweep-angle')
        if self.comp:
            k = self.comp; start, sweep = k['start'], k['sweep']; end = f"{start:g} + {sweep:g} * {k['ratio']}"
            if n.id == 'progress-arc' and k['ratio']: tr = [E('Transform', {'target': 'endAngle', 'value': end})]
            if n.id == 'progress-complement-arc' and k['ratio']: tr = [E('Transform', {'target': 'startAngle', 'value': end})]
        elif moving and not c.amb:  # "cover" arcs: they shrink back from their starting point
            tr = [E('Transform', {'target': 'startAngle', 'value': f'{start:g} + ({moving})'})]; sweep = -360
        if sweep < 0: start, sweep = start + sweep, -sweep
        if not sweep: return []
        cap = {'round': 'ROUND'}.get(s.get('cap'), 'BUTT')
        return self.part('PartDraw', n, c, (x + w / 2 - d / 2, y + h / 2 - d / 2, d, d), self.opacity(s, c),
                         lambda ox, oy: E('Arc', {'centerX': ox + d / 2, 'centerY': oy + d / 2, 'width': d, 'height': d, 'startAngle': start, 'endAngle': start + sweep,
                                                  'direction': 'CLOCKWISE'}, E('Stroke', {'color': self.fill(s), 'thickness': thick, 'cap': cap}), *tr),
                         pad=math.ceil(thick / 2) + 1)

    def launch(self, n, s, c):
        """Invisible disc that opens an application."""
        d = 2 * length(s['r'], c.w); size = {'x': 0, 'y': 0, 'width': d, 'height': d}
        return self.part('PartDraw', n, c, (c.x + length(s['cx'], c.w) - d / 2, c.y + length(s['cy'], c.h) - d / 2, d, d), 1,
                         E('Launch', {'target': LAUNCH[n.id]}), E('Ellipse', size, E('Fill', {'color': '#00000000'})), pad=None)

    def do_path(self, n, s, c):
        """WFF has no free-form path: convert it to an image, tinted afterwards."""
        if 'd' not in s: return []
        pts, cur = [], (0.0, 0.0)
        for op, args in re.findall(r'([MmLlHhVvAaZz])([^MmLlHhVvAaZz]*)', s['d']):
            v = [float(t) for t in re.findall(r'-?\d*\.?\d+', args)]; rel = op.islower(); step = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'A': 7, 'Z': 1}[op.upper()]
            for i in range(0, len(v), step):
                a = v[i:i + step]; ox, oy = cur if rel else (0, 0)
                if op in 'Hh': cur = (ox + a[0], cur[1])
                elif op in 'Vv': cur = (cur[0], oy + a[0])
                else: cur = (ox + a[-2], oy + a[-1])
                r = max(a[:2]) if op in 'Aa' else 0
                pts += [(cur[0] - r, cur[1] - r), (cur[0] + r, cur[1] + r)]
        x0, y0 = math.floor(min(p[0] for p in pts)) - 1, math.floor(min(p[1] for p in pts)) - 1
        w, h = math.ceil(max(p[0] for p in pts)) + 1 - x0, math.ceil(max(p[1] for p in pts)) + 1 - y0
        name = self.p.path(s['d'], s.get('fill-rule', 'nonzero'), (x0, y0, w, h))
        return self.part('PartImage', n, c, (c.x + x0, c.y + y0, w, h), self.opacity(s, c), E('Image', {'resource': name}), pad=None, tintColor=self.fill(s))

    # ---- text -------------------------------------------------------------
    def content(self, n, h24):
        """(template, expressions, estimated length) of the displayed text."""
        if self.comp:
            src = {'comp-text': 'TEXT', 'title': 'TITLE'}.get(n.id)
            return ('%s', [f'[COMPLICATION.{src}]'], 6) if src else None
        clock, fmt, up = None, None, n
        while up:
            if up.id in CLOCK and not clock: clock = up.id
            if fmt is None: fmt = up.style.get('DateText.format') if up.tag == 'DateText' or up is n.parent else None
            if up.tag == 'Clock': break
            up = up.parent
        if (static := self.p.static(n)): return static, [], max(map(len, self.p.strings[static].values()))
        if up and clock:
            hour = '[HOUR_0_23_Z]' if h24 else '[HOUR_1_12_Z]' if '02' in up.style.get('Clock.format-12h', '%d') else '[HOUR_1_12]'
            part = {'hour-text': [hour], 'minute-text': ['[MINUTE_Z]'], 'second-text': ['[SECOND_Z]'], 'time-text': [hour, '[MINUTE_Z]']}[clock]
            return ':'.join(['%s'] * len(part)), part, 2.2 * len(part)
        if fmt is None and n.id in ('date-text', 'date-text-aod'): return '%s', ['[DAY]'], 2
        if fmt is None:
            buf = n.style.get('text-buffer', '').lstrip('_')
            return (buf, [], len(buf)) if buf.strip() else None
        fmt = re.sub('%([TR])', lambda m: re.sub(r'\w', lambda x: '%' + x[0], STRFTIME[m[1]]), fmt)
        lit, params = '', []
        if fmt.startswith('UTC'): lit, params, fmt = '%s', ['[TIMEZONE_ABB]'], fmt[3:]  # Google's code puts the time zone name here
        for tok in re.findall(r'%.|[^%]+', fmt):
            if tok[0] == '%': lit += '%s'; params.append(STRFTIME[tok[1]])
            else: lit += tok
        return lit, params, len(lit) - 2 * len(params) + sum(WIDTH.get(p, 2) for p in params)

    def font(self, s, text, size):
        lit, params, _ = text
        tpl = lit if not params else E('Template', None, lit, *(E('Parameter', {'expression': e}) for e in params))
        ls = float(re.match(r'-?[\d.]+', s.get('letter-spacing', '0'))[0]) / size
        return E('Font', {'family': self.p.font(s['font-family'], max(0, round(-ls, 4))), 'size': size, 'color': self.fill(s), 'letterSpacing': ls if ls > 0 else None},
                 E('Upper', None, tpl) if s.get('text-transform') == 'uppercase' else tpl)

    def metrics(self, s): return font_metrics(inside(self.p.assets, self.p.assets / 'fonts' / f"{s['font-family']}.ttf"))

    def do_text(self, n, s, c):
        text = self.content(n, self.p.h24)
        if not text: 
            if not self.comp: self.p.skipped.add(f'text without content ({n.id or n.parent.id})')
            return []
        size = float(s['font-size']); off, cap = self.metrics(s)
        base = c.y + (length(s['y'], c.h) if 'y' in s else c.h / 2 + cap * size / 2)
        x = c.x + length(s.get('x', 0), c.w)
        align = {'middle': 'CENTER', 'end': 'END'}.get(s.get('text-anchor'), 'START')
        shrink = self.comp and float(s.get('min-font-size', size)) < size
        w, h = (c.w if shrink else size * (.72 * text[2] + .6)), size * 1.5
        box = (x - {'CENTER': w / 2, 'END': w}.get(align, 0), base - h / 2 - off * size, w, h)
        return self.part('PartText', n, c, box, self.opacity(s, c), E('Text', {'align': align, 'maxLines': 1, 'isAutoSize': 'TRUE' if shrink else None}, self.font(s, text, size)), pad=None)

    def do_textArc(self, n, s, c):
        """Text whose baseline follows a circle; TextCircular centres the line on its radius."""
        text = self.content(n, self.p.h24)
        if not text or 'r' not in s: return []
        size, r = float(s['font-size']), length(s['r'], c.w)
        x, y = c.x + length(s.get('x', 0), c.w), c.y + length(s.get('y', 0), c.h) + r
        inward, anchor = r < 0, s.get('text-anchor', 'start')
        at = float(s.get('start-angle', 0)) + (180 if inward else 0)
        r = abs(r) + (-1 if inward else 1) * self.metrics(s)[0] * size
        half = min(170, math.degrees(size * (.72 * text[2] + .8) / r) / 2)
        lo, hi = (at - half, at + half) if anchor == 'middle' else (at, at + 2 * half) if (anchor == 'start') != inward else (at - 2 * half, at)
        mid = math.radians((lo + hi) / 2)
        if half > 60: bx, by, reach = x, y, r + size  # long text: the whole circle
        else: bx, by, reach = x + r * math.sin(mid), y - r * math.cos(mid), 2 * r * math.sin(math.radians(half) / 2) + size
        a, b = (hi, lo) if inward else (lo, hi)
        align = {'middle': 'CENTER', 'end': 'END'}.get(anchor, 'START')
        return self.part('PartText', n, c, (bx - reach, by - reach, 2 * reach, 2 * reach), self.opacity(s, c),
                         lambda ox, oy: E('TextCircular', {'centerX': ox + reach + x - bx, 'centerY': oy + reach + y - by, 'width': 2 * r, 'height': 2 * r, 'startAngle': a, 'endAngle': b,
                                                           'direction': 'COUNTER_CLOCKWISE' if inward else 'CLOCKWISE', 'align': align}, self.font(s, text, size)))
