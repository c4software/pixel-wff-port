"""Complications: content per data type, from the same CSS styles as the Pele engine."""
import math
from dataclasses import replace
from pele import length
from render import Ctx, Renderer, apply, compose
from tree import E

# An empty range (min = max, or a target of 0) counts as no progress.
RATIO = {'RANGED_VALUE': '([COMPLICATION.RANGED_VALUE_MAX] > [COMPLICATION.RANGED_VALUE_MIN] ? clamp(([COMPLICATION.RANGED_VALUE_VALUE] - [COMPLICATION.RANGED_VALUE_MIN]) / '
                         '([COMPLICATION.RANGED_VALUE_MAX] - [COMPLICATION.RANGED_VALUE_MIN]), 0, 1) : 0)',
         'GOAL_PROGRESS': '([COMPLICATION.GOAL_PROGRESS_TARGET_VALUE] > 0 ? clamp([COMPLICATION.GOAL_PROGRESS_VALUE] / [COMPLICATION.GOAL_PROGRESS_TARGET_VALUE], 0, 1) : 0)'}
ICON, TITLE = '[COMPLICATION.MONOCHROMATIC_IMAGE] != null', '[COMPLICATION.TITLE] != null'
ALL = [(f'({ICON}) && ({TITLE})', 'comp-w-icon comp-w-title comp-layout-icon-title'), (ICON, 'comp-w-icon comp-layout-icon'),
       (TITLE, 'comp-w-title comp-layout-title'), (None, '')]
WITH_TITLE = ALL[1:]


def arc_span(s):
    """(start, sweep) of a ComplicationArc, in degrees."""
    sweep = float(s['Complication.sweep-angle'])
    return float(s.get('angle', 0)) + (float(s['Complication.center-angle']) - sweep / 2 if 'Complication.center-angle' in s else float(s['Complication.start-angle'])), sweep


class Complication(Renderer):
    halo = False  # True to draw only the shadow behind a round complication, False to draw everything else

    def faces(self, n, c, kind, ctype, view):
        """Content of a complication for one data type; one branch per presence of an icon or a title."""
        variants = [(None, '')] if 'IMAGE' in ctype else ALL if kind == 'ComplicationArc' or kind == 'ComplicationBulb' and ctype == 'SHORT_TEXT' else WITH_TITLE
        if self.halo: variants = variants[-1:]  # the shadow does not depend on the icon or the title
        make = {'ComplicationBulb': self.bulb, 'ComplicationArc': self.arc, 'ComplicationLinear': self.linear}[kind]
        body = []
        for _, extra in variants:
            m = view.restyle(n, [ctype.lower().replace('_', '-'), *extra.split()])
            self.icon, self.title = 'IMAGE' in ctype or 'comp-w-icon' in extra, 'comp-w-title' in extra
            self.comp = {'ratio': RATIO.get(ctype), 'start': 0, 'sweep': 360, 'type': ctype}
            body.append(make(m, c)); self.comp = None
        for step in reversed(c.dyn): body = [self.move((0, 0), b, step) for b in body]
        if len(variants) == 1: return body[0]
        names = [f'v{i}' for i in range(len(variants) - 1)]
        return [E('Condition', None, E('Expressions', None, *(E('Expression', {'name': v}, cond) for v, (cond, _) in zip(names, variants))),
                  *(E('Compare', {'expression': v}, *b, key=(i,)) for i, (v, b) in enumerate(zip(names, body))),
                  E('Default', None, *body[-1], key=(99,)), key=(0, 0))]

    def weighted(self, thick, cap): return E('WeightedStroke', {'colors': '[COMPLICATION.WEIGHTED_ELEMENTS_COLORS]', 'weights': '[COMPLICATION.WEIGHTED_ELEMENTS_WEIGHTS]',
                                                               'thickness': thick, 'discreteGap': 3, 'cap': cap})

    def bulb(self, n, c):
        s = self.style(n, c.amb)
        x, y, w, h = self.place(s, c)
        self.comp |= {'start': float(s.get('Complication.start-angle', 180)), 'sweep': float(s.get('Complication.sweep-angle', 360))}
        c = replace(c, x=x, y=y, w=w, h=h, alpha=c.alpha * self.alpha(n, c.amb), dyn=())
        shadow = self.child(n, 'background-image').ord
        out = [e for e in self.kids(n, c) if (e.key[0] == shadow) == self.halo]
        if self.comp['type'] == 'WEIGHTED_ELEMENTS' and not self.halo:
            bar = next(k for k in n.walk() if k.id == 'background-arc'); b = self.style(bar, c.amb); t = length(b.get('arc-width', 8), w); d = length(b['width'], w)
            a0, a1 = self.comp['start'], self.comp['start'] + self.comp['sweep']
            out = [e for e in out if e.key[0] != bar.ord] + self.part('PartDraw', bar, c, (x + (w - d) / 2, y + (h - d) / 2, d, d), c.alpha * (.5 if c.amb else 1), lambda ox, oy: E(
                'Arc', {'centerX': ox + d / 2, 'centerY': oy + d / 2, 'width': d, 'height': d, 'startAngle': a0, 'endAngle': a1, 'direction': 'CLOCKWISE'}, self.weighted(t, 'ROUND')), pad=math.ceil(t))
        return out

    def comp_image(self, n, s, c):
        """A provider may supply an already coloured icon, which ignores tintColor: use it as a mask."""
        return self.icon_at(n, c, self.place(s, c), self.opacity(s, c), self.fill(s))

    def icon_at(self, n, c, box, alpha, color):
        if self.comp['type'] == 'SMALL_IMAGE':
            return self.part('PartImage', n, c, box, alpha, E('Image', {'resource': '[COMPLICATION.SMALL_IMAGE]'}), pad=None)
        g = self.part('Group', n, c, box, alpha, pad=None, name='icon')[0]
        size = {'x': 0, 'y': 0, 'width': g.attrs['width'], 'height': g.attrs['height']}
        return [g.but(kids=[E('PartDraw', {**size, 'renderMode': 'SOURCE'}, E('Rectangle', size, E('Fill', {'color': color}))),
                            E('PartImage', {**size, 'renderMode': 'MASK'}, E('Image', {'resource': '[COMPLICATION.MONOCHROMATIC_IMAGE]'}))])]

    @staticmethod
    def child(n, node_id): return next((k for k in n.walk() if k.id == node_id), None)

    def side(self, n, base, amb):
        """Content shown in ambient mode: the "-aod" version if the face displays it, else the active one."""
        aod = self.child(n, base + '-aod')
        return aod if amb and aod and self.alpha(aod, True) else self.child(n, base)

    def line(self, *parts):
        """Fonts of a line made of a title and a text, given as (style, opacity); opacity of the whole; length in characters."""
        parts = [(s, a, f'[COMPLICATION.{name}]') for (s, a), name in zip(parts, ('TITLE', 'TEXT')) if name == 'TEXT' or self.title and a]
        top, size, fonts = max(a for _, a, _ in parts), float(parts[-1][0]['font-size']), []
        for s, a, source in parts:
            shade = '' if a == top else f'@{round(255 * a / top)}'
            fonts.append(self.font({**s, 'fill': self.fill(s) + shade}, ('%s', [source], 6), size))
        if len(parts) > 1:  # the watch trims spaces: separate the two with an invisible letter
            fonts.insert(1, fonts[0].but({**fonts[0].attrs, 'color': '#00000000'}, ['i']))
        return fonts, top, ' + '.join(f'textLength({source})' for *_, source in parts)

    def linear(self, n, c):
        s = self.style(n, c.amb); x, y, w, h = self.place(s, c)
        c = replace(c, alpha=c.alpha * self.alpha(n, c.amb), dyn=())
        row, out = self.side(n, 'linear-content', c.amb), []
        ts = self.style(self.child(row, 'comp-text'), c.amb); size = float(ts['font-size']); off, cap = self.metrics(ts)
        box = self.child(row, 'image-container')
        img = next(k for k in box.walk() if k.tag == 'image')
        ic = Ctx(0, 0, *self.place(box.style, Ctx(0, 0, w, h))[2:]); iw = self.place(img.style, ic)[2]
        pill = next((k for k in self.child(self.child(n, 'linear-content'), 'background').kids if k.tag == 'rect'), None) if not c.amb else None
        if pill and not self.hidden(pill.parent):
            p = pill.style; a = self.alpha(pill, False) * self.alpha(pill.parent, False)
            out += self.do_rect(pill, {**p, 'x': '0', 'width': '100%', 'height': '100%'}, replace(c, x=x, y=y, w=w, h=h, alpha=c.alpha * max(a, .3)))
        if 'left' not in row.style.get('anchor', ''): x, w = x + w / 2 - self.canvas[0] / 2, self.canvas[0]  # centred text may overflow the widget
        left, gap, text = 'left' in row.style.get('anchor', ''), size * .3, 'IMAGE' not in self.comp['type']
        used = iw * self.icon + gap * (self.icon and text)
        ts = {**ts, 'text-transform': 'uppercase'}; tt = self.style(self.child(row, 'title'), c.amb)
        fonts, shade, chars = self.line(({**tt, 'text-transform': 'uppercase'}, self.opacity(tt, c)), (ts, self.opacity(ts, c)))
        length_px = f'{size * .6:g} * clamp({chars}, 1, 9)'
        room = w - used - (0 if left else size * .4)
        base = y + h / 2 + cap * size / 2
        parts = []
        if self.icon:
            ix = x if left else x + (0 if text else (w - iw) / 2)
            disc = self.child(n, 'icon-background')
            if disc and not self.hidden(disc) and not c.amb:
                r = length(disc.style['r'], w); parts += self.part('PartDraw', disc, c, (ix + iw / 2 - r, y + h / 2 - r, 2 * r, 2 * r), c.alpha, lambda ox, oy: E(
                    'Ellipse', {'x': ox, 'y': oy, 'width': 2 * r, 'height': 2 * r}, E('Fill', {'color': self.fill(disc.style)})))
            parts += self.icon_at(img, c, (ix, y + (h - iw) / 2, iw, iw), c.alpha, self.fill(self.style(img, c.amb)))
        if text:
            align = 'START' if left or self.icon else 'CENTER'
            tx = x + used if left or self.icon else x + (w - room) / 2
            parts += self.part('PartText', img, c, (tx, base - size * .75 - off * size, room, size * 1.5), shade,
                               E('Text', {'align': align, 'maxLines': 1, 'ellipsis': 'TRUE'}, *fonts), pad=None, sub=5)
        if self.icon and text and not left:  # icon + text centred together, based on the text length
            parts = self.move((img.ord, 9), parts, ('move', f'clamp(({w - used:g} - {length_px}) / 2, 0, {w:g})', '0'))
        return out + parts

    def arc(self, n, c):
        s = self.style(n, c.amb); x, y, w, h = self.place(s, c)
        ctype, ratio = self.comp['type'], self.comp['ratio']
        c = replace(c, alpha=c.alpha * self.alpha(n, c.amb), dyn=())
        cx, cy, d = x + w / 2, y + h / 2, w
        turn, flip = float(s.get('angle', 0)), s.get('Complication.flipped') == 'true'
        start, sweep = arc_span(s)
        last = start + sweep
        content = self.side(n, 'text-content', c.amb)
        tn = self.child(content, 'comp-text'); ts = self.style(tn, c.amb); size = float(ts['font-size'])
        bar = self.child(n, 'progress-arc'); bs = self.style(bar, c.amb); thick = length(bs['arc-width'], w)
        img = next(k for k in n.walk() if k.tag == 'image'); icon = length(self.child(n, 'image-container').style['width'], w)
        deg = lambda px: math.degrees(px / (d / 2))
        gap = deg(4); t0 = start + (deg(icon) + gap if self.icon else 0)
        alpha = c.alpha * self.alpha(content, c.amb)
        node = self.child(content, 'title')
        fonts, shade, chars = self.line(*((self.style(k, c.amb), min(1, float(self.style(k, c.amb).get('fill-opacity', 1))) * self.alpha(k.parent, c.amb)) for k in (node, tn)))
        alpha *= shade
        # As in Pele, the progress arc starts after the text, based on its length (a digit is ~0.6 em; 7 characters at most, 14 with a title).
        begin = f'({t0 + gap + deg(thick / 2):g} + {deg(size * .6):g} * clamp({chars}, 1, {14 if len(fonts) > 1 else 7}))'
        end = f'{begin} + ({last:g} - {begin}) * {ratio}'

        def stroke(node, st, a0, a1, a, t, *extra, paint=None):
            return self.part('PartDraw', node, c, (cx - d / 2, cy - d / 2, d, d), a, lambda ox, oy: E(
                'Arc', {'centerX': ox + d / 2, 'centerY': oy + d / 2, 'width': d, 'height': d, 'startAngle': a0, 'endAngle': a1, 'direction': 'CLOCKWISE'},
                paint or E('Stroke', {'color': self.fill(st), 'thickness': t, 'cap': 'ROUND'}), *extra), pad=math.ceil(t / 2) + 1)

        def label(a0, a1, align):
            off, cap = self.metrics(ts); r = h / 2 - length(ts['y'], h)  # baseline; when flipped, it moves to the other side of the capitals
            r += (cap - off if flip else off) * size
            a, b = (a1, a0) if flip else (a0, a1)
            return [E('PartText', {'x': 0, 'y': 0, 'width': self.canvas[0], 'height': self.canvas[1], 'alpha': None if alpha == 1 else round(255 * alpha)},
                      E('TextCircular', {'centerX': cx, 'centerY': cy, 'width': 2 * r, 'height': 2 * r, 'startAngle': a, 'endAngle': b,
                                         'direction': 'COUNTER_CLOCKWISE' if flip else 'CLOCKWISE', 'align': align,
                                         # End-aligned text lands exactly on the limit: a rounding error is enough for the watch to truncate it.
                                         'ellipsis': None if align == 'END' else 'TRUE'}, *fonts), key=(tn.ord, 0))]

        def picture(at):
            t = math.radians(at); r = d / 2
            box = (cx + r * math.sin(t) - icon / 2, cy - r * math.cos(t) - icon / 2, icon, icon)
            m = replace(c, m=compose(c.m, box[0] + icon / 2, box[1] + icon / 2, at + (180 if flip else 0)))
            return self.icon_at(img, m, box, c.alpha, self.fill(self.style(img, c.amb)))

        out = []
        # Pill background: "arc-fill-background" (curved) or "arc-background" (text or image only).
        for bg in (self.child(n, 'arc-fill-background'), next((k for k in (self.child(n, 'arc-background') or n).kids if k.tag == 'arc' and 'color-c' in k.classes), None)):
            if bg is None or self.hidden(bg) or self.hidden(bg.parent) or c.amb: continue
            b = bg.style; a0 = turn + float(b.get('start-angle', 0))
            out += stroke(bg, b, a0, a0 + float(b.get('sweep-angle', 60)),
                          self.opacity(b, c) * self.alpha(bg, False) * (1 if bg.id else self.alpha(bg.parent, False)), length(b['arc-width'], w))
        if self.icon: out += picture(start + (sweep if 'IMAGE' in ctype else deg(icon)) / 2)
        if ctype in RATIO or ctype == 'WEIGHTED_ELEMENTS':
            back = self.child(n, 'background-arc'); move = E('Transform', {'target': 'startAngle', 'value': begin})
            fade = self.alpha(back.parent, c.amb)
            if ctype in RATIO:
                k = self.style(back, c.amb); out += stroke(back, k, t0, last, self.opacity(k, c) * fade * (.3 if self.opacity(k, c) == c.alpha else 1), thick, move)
                out += stroke(bar, bs, t0, last, self.opacity(bs, c) * self.alpha(bar, c.amb), thick, move, E('Transform', {'target': 'endAngle', 'value': end}))
                if not self.hidden(ind := self.child(n, 'progress-indicator')) and not c.amb:
                    dots = []
                    for name in ('indicator-background', 'indicator'):
                        k = self.child(n, name); r = length(k.style['r'], w)
                        if not self.hidden(k): dots += self.do_circle(k, {'r': str(r), 'fill': self.fill(k.style)}, replace(c, x=cx, y=cy - d / 2, m=(0, *c.m[1:])))
                    out += self.move((ind.ord, 0), dots, ('rot', *apply(c.m, cx, cy), end))
            else:
                out += stroke(bar, bs, t0, last, c.alpha * (.5 if c.amb else 1), thick, move, paint=self.weighted(thick, 'ROUND'))
            out += label(t0, last, 'END' if flip else 'START')
        elif 'IMAGE' not in ctype: out += label(t0, last, 'CENTER')
        return out
