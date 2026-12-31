"""Complications: content per data type, from the same CSS styles as the Pele engine."""
import math
from dataclasses import replace
from pele import length
from render import Ctx, Renderer, apply
from tree import E

# An empty range (min = max, or a target of 0) counts as no progress.
RATIO = {'RANGED_VALUE': '([COMPLICATION.RANGED_VALUE_MAX] > [COMPLICATION.RANGED_VALUE_MIN] ? clamp(([COMPLICATION.RANGED_VALUE_VALUE] - [COMPLICATION.RANGED_VALUE_MIN]) / '
                         '([COMPLICATION.RANGED_VALUE_MAX] - [COMPLICATION.RANGED_VALUE_MIN]), 0, 1) : 0)',
         'GOAL_PROGRESS': '([COMPLICATION.GOAL_PROGRESS_TARGET_VALUE] > 0 ? clamp([COMPLICATION.GOAL_PROGRESS_VALUE] / [COMPLICATION.GOAL_PROGRESS_TARGET_VALUE], 0, 1) : 0)'}
ICON, TITLE = '[COMPLICATION.MONOCHROMATIC_IMAGE] != null', '[COMPLICATION.TITLE] != null'
VARIANTS = {'SHORT_TEXT': [(f'({ICON}) && ({TITLE})', 'comp-w-icon comp-w-title comp-layout-icon-title'), (ICON, 'comp-w-icon comp-layout-icon'),
                           (TITLE, 'comp-w-title comp-layout-title'), (None, '')]}
WITH_ICON = [(ICON, 'comp-w-icon comp-layout-icon'), (None, '')]
WITH_TITLE = [WITH_ICON[0], (TITLE, 'comp-w-title comp-layout-title'), (None, '')]


class Complication(Renderer):
    def faces(self, n, c, kind, ctype, view):
        """Content of a complication for one data type; one branch per presence of an icon or a title."""
        variants = [(None, '')] if 'IMAGE' in ctype else VARIANTS.get(ctype, WITH_TITLE) if kind == 'ComplicationBulb' else WITH_ICON
        make = {'ComplicationBulb': self.bulb, 'ComplicationArc': self.arc, 'ComplicationLinear': self.linear}[kind]
        body = []
        for _, extra in variants:
            m = view.restyle(n, [ctype.lower().replace('_', '-'), *extra.split()])
            self.icon = 'IMAGE' in ctype or 'comp-w-icon' in extra
            self.comp = {'ratio': RATIO.get(ctype), 'start': 0, 'sweep': 360, 'type': ctype}
            body.append(make(m, c)); self.comp = None
        for step in reversed(c.dyn): body = [self.move(c, (0, 0), b, step) for b in body]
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
        out = self.kids(n, c)
        if self.comp['type'] == 'WEIGHTED_ELEMENTS':
            bar = next(k for k in n.walk() if k.id == 'background-arc'); b = self.style(bar, c.amb); t = length(b.get('arc-width', 8), w); d = length(b['width'], w)
            a0, a1 = self.comp['start'], self.comp['start'] + self.comp['sweep']
            out = [e for e in out if e.key[0] != bar.ord] + self.part('PartDraw', bar, c, (x + (w - d) / 2, y + (h - d) / 2, d, d), c.alpha * (.5 if c.amb else 1), lambda ox, oy: E(
                'Arc', {'centerX': ox + d / 2, 'centerY': oy + d / 2, 'width': d, 'height': d, 'startAngle': a0, 'endAngle': a1, 'direction': 'CLOCKWISE'}, self.weighted(t, 'ROUND')), pad=math.ceil(t))
        return out

    def comp_image(self, n, s, c):
        """A provider may supply an already coloured icon, which ignores tintColor: use it as a mask."""
        box = self.place(s, c)
        if self.comp['type'] == 'SMALL_IMAGE':
            return self.part('PartImage', n, c, box, self.opacity(s, c), E('Image', {'resource': '[COMPLICATION.SMALL_IMAGE]'}), pad=None)
        return self.icon_at(n, c, box, self.opacity(s, c), self.fill(s))

    def icon_at(self, n, c, box, alpha, color, sub=0):
        g = self.part('Group', n, c, box, alpha, pad=None, sub=sub, name='icon')[0]
        size = {'x': 0, 'y': 0, 'width': g.attrs['width'], 'height': g.attrs['height']}
        return [g.but(kids=[E('PartDraw', {**size, 'renderMode': 'SOURCE'}, E('Rectangle', size, E('Fill', {'color': color}))),
                            E('PartImage', {**size, 'renderMode': 'MASK'}, E('Image', {'resource': '[COMPLICATION.MONOCHROMATIC_IMAGE]'}))])]

    @staticmethod
    def child(n, node_id, tag=None, under=None):
        for k in n.walk():
            if k.id == node_id and (tag is None or k.tag == tag):
                up = k
                while up and up.id != under: up = up.parent
                if under is None or up: return k

    def side(self, n, base, amb):
        """Content shown in ambient mode: the "-aod" version if the face displays it, else the active one."""
        aod = self.child(n, base + '-aod')
        return base + '-aod' if amb and aod and self.alpha(aod, True) else base

    def linear(self, n, c):
        s = self.style(n, c.amb); x, y, w, h = self.place(s, c)
        c = replace(c, alpha=c.alpha * self.alpha(n, c.amb), dyn=())
        side = self.side(n, 'linear-content', c.amb)
        row, out = self.child(n, side), []
        ts = self.style(self.child(n, 'comp-text', under=side), c.amb); size = float(ts['font-size']); off, cap = self.metrics(ts)
        box = self.child(n, 'image-container', under=side)
        img = next(k for k in box.walk() if k.tag == 'image')
        ic = Ctx(0, 0, *self.place(box.style, Ctx(0, 0, w, h))[2:]); iw = self.place(img.style, ic)[2]
        pill = next((k for k in self.child(n, 'background', under='linear-content').kids if k.tag == 'rect'), None) if not c.amb else None
        if pill and not self.hidden(pill.parent):
            p = pill.style; a = self.alpha(pill, False) * self.alpha(pill.parent, False)
            out += self.do_rect(pill, {**p, 'x': '0', 'width': '100%', 'height': '100%'}, replace(c, x=x, y=y, w=w, h=h, alpha=c.alpha * max(a, .3)))
        left, gap, text = 'left' in row.style.get('anchor', ''), size * .3, 'IMAGE' not in self.comp['type']
        used = iw * self.icon + gap * (self.icon and text)
        length_px = f'{size * .6:g} * clamp(textLength([COMPLICATION.TEXT]), 1, 9)'
        room = w - used - (0 if left else size * .4)
        base = y + h / 2 + cap * size / 2
        parts = []
        if self.icon:
            ix = x if left else x + (0 if text else (w - iw) / 2)
            disc = self.child(n, 'icon-background')
            if disc and not self.hidden(disc) and not c.amb:
                r = length(disc.style['r'], w); parts += self.part('PartDraw', disc, c, (ix + iw / 2 - r, y + h / 2 - r, 2 * r, 2 * r), c.alpha, lambda ox, oy: E(
                    'Ellipse', {'x': ox, 'y': oy, 'width': 2 * r, 'height': 2 * r}, E('Fill', {'color': self.fill(disc.style)})))
            parts += self.icon_at(img, c, (ix, y + (h - iw) / 2, iw, iw), c.alpha, self.fill(self.style(img, c.amb))) if self.comp['type'] != 'SMALL_IMAGE' else \
                self.part('PartImage', img, c, (ix, y + (h - iw) / 2, iw, iw), c.alpha, E('Image', {'resource': '[COMPLICATION.SMALL_IMAGE]'}), pad=None)
        if text:
            align = 'START' if left or self.icon else 'CENTER'
            tx = x + used if left or self.icon else x + (w - room) / 2
            ts = {**ts, 'text-transform': 'uppercase'}
            parts += self.part('PartText', img, c, (tx, base - size * .75 - off * size, room, size * 1.5), self.opacity(ts, c),
                               E('Text', {'align': align, 'maxLines': 1, 'ellipsis': 'TRUE'}, self.font(ts, ('%s', ['[COMPLICATION.TEXT]'], 6), size)), pad=None, sub=5)
        if self.icon and text and not left:  # icon + text centred together, based on the text length
            parts = self.move(c, (img.ord, 9), parts, ('move', f'clamp(({w - used:g} - {length_px}) / 2, 0, {w:g})', '0'))
        return out + parts

    def arc(self, n, c):
        s = self.style(n, c.amb); x, y, w, h = self.place(s, c)
        ctype, ratio = self.comp['type'], self.comp['ratio']
        c = replace(c, alpha=c.alpha * self.alpha(n, c.amb), dyn=())
        cx, cy, d = x + w / 2, y + h / 2, w
        turn, flip = float(s.get('angle', 0)), s.get('Complication.flipped') == 'true'
        sweep = float(s['Complication.sweep-angle'])
        start = turn + (float(s['Complication.center-angle']) - sweep / 2 if 'Complication.center-angle' in s else float(s['Complication.start-angle']))
        last = start + sweep
        side = self.side(n, 'text-content', c.amb)
        tn = self.child(n, 'comp-text', under=side); ts = self.style(tn, c.amb); size = float(ts['font-size'])
        bar = self.child(n, 'progress-arc'); bs = self.style(bar, c.amb); thick = length(bs['arc-width'], w)
        img = next(k for k in n.walk() if k.tag == 'image'); icon = length(self.child(n, 'image-container').style['width'], w)
        deg = lambda px: math.degrees(px / (d / 2))
        gap = deg(4); t0 = start + (deg(icon) + gap if self.icon else 0)
        alpha = c.alpha * self.alpha(self.child(n, side), c.amb)
        # As in Pele, the progress arc starts after the text, based on its length (a digit is ~0.6 em, 7 characters at most).
        begin = f'({t0 + gap + deg(thick / 2):g} + {deg(size * .6):g} * clamp(textLength([COMPLICATION.TEXT]), 1, 7))'
        end = f'{begin} + ({last:g} - {begin}) * {ratio}'

        def stroke(node, st, a0, a1, a, t, *extra, paint=None, sub=0):
            return self.part('PartDraw', node, c, (cx - d / 2, cy - d / 2, d, d), a, lambda ox, oy: E(
                'Arc', {'centerX': ox + d / 2, 'centerY': oy + d / 2, 'width': d, 'height': d, 'startAngle': a0, 'endAngle': a1, 'direction': 'CLOCKWISE'},
                paint or E('Stroke', {'color': self.fill(st), 'thickness': t, 'cap': 'ROUND'}), *extra), pad=math.ceil(t / 2) + 1, sub=sub)

        def label(a0, a1, align):
            off, cap = self.metrics(ts); r = h / 2 - length(ts['y'], h)  # baseline; when flipped, it moves to the other side of the capitals
            r += (cap - off if flip else off) * size
            a, b = (a1, a0) if flip else (a0, a1)
            font = self.font(ts, ('%s', ['[COMPLICATION.TEXT]'], 6), size)
            return [E('PartText', {'x': 0, 'y': 0, 'width': self.canvas[0], 'height': self.canvas[1], 'alpha': None if alpha == 1 else round(255 * alpha)},
                      E('TextCircular', {'centerX': cx, 'centerY': cy, 'width': 2 * r, 'height': 2 * r, 'startAngle': a, 'endAngle': b,
                                         'direction': 'COUNTER_CLOCKWISE' if flip else 'CLOCKWISE', 'align': align,
                                         # End-aligned text lands exactly on the limit: a rounding error is enough for the watch to truncate it.
                                         'ellipsis': None if align == 'END' else 'TRUE'}, font), key=(tn.ord, 0))]

        def picture(at):
            t = math.radians(at); r = d / 2
            box = (cx + r * math.sin(t) - icon / 2, cy - r * math.cos(t) - icon / 2, icon, icon)
            m = replace(c, m=self.spin(c.m, box, at + (180 if flip else 0)))
            if ctype == 'SMALL_IMAGE': return self.part('PartImage', img, m, box, c.alpha, E('Image', {'resource': '[COMPLICATION.SMALL_IMAGE]'}), pad=None)
            return self.icon_at(img, m, box, c.alpha, self.fill(self.style(img, c.amb)))

        out = []
        # Pill background: "arc-fill-background" (curved) or "arc-background" (text or image only).
        for bg in (self.child(n, 'arc-fill-background'), next((k for k in (self.child(n, 'arc-background') or n).kids if k.tag == 'arc' and 'color-c' in k.classes), None)):
            if bg is None or self.hidden(bg) or self.hidden(bg.parent) or c.amb: continue
            b = bg.style
            out += stroke(bg, b, turn + float(b.get('start-angle', 0)), turn + float(b.get('start-angle', 0)) + float(b.get('sweep-angle', 60)),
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
                    for i, name in enumerate(('indicator-background', 'indicator')):
                        k = self.child(n, name); r = length(k.style['r'], w)
                        if not self.hidden(k): dots += self.do_circle(k, {'r': str(r), 'fill': self.fill(k.style)}, replace(c, x=cx, y=cy - d / 2, m=(0, *c.m[1:])))
                    out += self.move(c, (ind.ord, 0), dots, ('rot', *apply(c.m, cx, cy), end))
            else:
                out += stroke(bar, bs, t0, last, c.alpha * (.5 if c.amb else 1), thick, move, paint=self.weighted(thick, 'ROUND'))
            out += label(t0, last, 'END' if flip else 'START')
        elif 'IMAGE' not in ctype: out += label(t0, last, 'CENTER')
        return out

    @staticmethod
    def spin(m, box, a):
        from render import compose
        return compose(m, box[0] + box[2] / 2, box[1] + box[3] / 2, a)
