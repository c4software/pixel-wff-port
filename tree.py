"""XML tree of the face, and merging of the renders made for each combination of settings.

Every element has a key (order of the Pele node it comes from). When one node is rendered in two
combinations, the results are compared: if identical it is emitted once, if different it becomes a choice.
"""
from xml.sax.saxutils import escape, quoteattr

COLORS = ('color', 'tintColor')
CONTAINERS = ('Group', 'AnalogClock', 'Condition', 'Compare', 'Default')
DIRECT = ('PartText', 'PartImage', 'PartDraw', 'Group', 'Condition', 'AnalogClock')


class E:
    def __init__(self, tag, attrs=None, *kids, key=None):
        self.tag, self.key, self._xml = tag, key, None
        self.attrs = {k: v for k, v in (attrs or {}).items() if v is not None}
        self.kids = [k for k in kids if k]

    def but(self, attrs=None, kids=None):
        return E(self.tag, self.attrs if attrs is None else attrs, *(self.kids if kids is None else kids), key=self.key)

    @property
    def meta(self): return [k for k in self.kids if isinstance(k, str) or k.key is None]

    @property
    def content(self): return [k for k in self.kids if not isinstance(k, str) and k.key is not None]

    def walk(self):
        yield self
        for k in self.kids:
            if not isinstance(k, str): yield from k.walk()

    def __str__(self):
        if self._xml is None:
            num = lambda v: f'{round(v, 4):.10g}' if isinstance(v, float) else str(v)
            a = ''.join(f' {k}={quoteattr(num(v))}' for k, v in self.attrs.items())
            body = ''.join(escape(k) if isinstance(k, str) else str(k) for k in self.kids)
            self._xml = f'<{self.tag}{a}>{body}</{self.tag}>' if body else f'<{self.tag}{a}/>'
        return self._xml


class Switch(E):
    """Choice along one axis: {value: [elements]}."""

    def __init__(self, axis, options, key):
        super().__init__('#switch', {'axis': axis}, key=key)
        self.axis, self.options = axis, options

    def walk(self):
        yield self
        for es in self.options.values():
            for e in es: yield from e.walk()

    def __str__(self): return f'#{self.axis}' + repr({v: [str(e) for e in es] for v, es in self.options.items()})


def rows(lists):
    """Aligns lists of elements by key."""
    maps = [{e.key: e for e in l} for l in lists]
    for k in sorted({k for m in maps for k in m}):
        yield k, [m.get(k) for m in maps]


def coloured(e):
    """Whether everything the element draws has a colour; an image used as a mask draws nothing itself."""
    return all(any(a in x.attrs for x in k.walk() for a in COLORS) or k.attrs.get('renderMode') == 'MASK' for k in e.walk() if k.tag.startswith('Part'))


def bake(e, alpha):
    """Moves the opacity of an element into its colours ("color-a@204")."""
    def faded(v):
        name, _, old = v.partition('@')
        return f'{name}@{round(int(old or 255) * alpha / 255)}'
    def tint(k): return k if isinstance(k, str) else k.but({a: faded(v) if a in COLORS else v for a, v in k.attrs.items()}, [tint(x) for x in k.kids])
    e = tint(e)
    return e.but({a: v for a, v in e.attrs.items() if a != 'alpha'})


def join_colors(lists):
    """Style variants that depend on the palette: same shapes, only the colours change ("a|black|f")."""
    def one(es):
        ref = next(e for e in es if e is not None)
        if isinstance(ref, str): return ref
        same = [e if e is not None and not isinstance(e, str) and e.tag == ref.tag else None for e in es]
        if len({e.attrs.get('alpha', 255) for e in same if e}) > 1 and all(coloured(e) for e in same if e):  # the opacity differs too: carry it in the colours
            same = [e and bake(e, e.attrs.get('alpha', 255)) for e in same]; ref = next(e for e in same if e)
        attrs = dict(ref.attrs)
        for a in COLORS:
            if a in attrs:
                vals = [e.attrs.get(a, 'none') if e else 'none' for e in same]
                attrs[a] = vals[0] if len(set(vals)) == 1 else '|'.join(vals)
        meta = [one([(e.meta[i] if e and i < len(e.meta) else None) for e in same]) for i in range(len(ref.meta))]
        return ref.but(attrs, meta + [one(r) for _, r in rows([e.content if e else [] for e in same])])
    return [one(r) for _, r in rows(lists)]


def join_ambient(on, amb, canvas):
    """Cross-fade between the active screen and ambient mode."""
    def variant(a): return E('Variant', {'mode': 'AMBIENT', 'target': 'alpha', 'value': a})
    def alpha(e): return e.attrs.get('alpha', 255)
    def fade(e, a, b):
        if e.tag not in DIRECT[:4] and not e.tag.endswith('Hand'):
            e = group(canvas, e, key=e.key)
        attrs = {**e.attrs, 'alpha': a}
        if a == 255: del attrs['alpha']
        return e.but(attrs, ([variant(b)] if a != b else []) + e.kids)
    def bare(e): return str(e.but({k: v for k, v in e.attrs.items() if k != 'alpha'}))
    out = []
    for key, (a, b) in rows([on, amb]):
        if a and b:
            if bare(a) == bare(b):
                out.append(fade(a, alpha(a), alpha(b)) if alpha(a) != alpha(b) else a); continue
            if a.tag == b.tag and a.tag in CONTAINERS and bare(a.but(kids=a.meta)) == bare(b.but(kids=b.meta)):
                e = a.but(kids=a.meta + join_ambient(a.content, b.content, canvas))
                out.append(fade(e, alpha(a), alpha(b)) if alpha(a) != alpha(b) else e); continue
        if a and alpha(a): out.append(fade(a, alpha(a), 0))
        if b and alpha(b):
            e = fade(b, 0, alpha(b)); e.key = (*key, 1); out.append(e)
    return out


def join(axis, lists):
    """Merges {value: [elements]}; a None value does not apply (complication not present)."""
    lists = {v: l for v, l in lists.items() if l is not None}
    if len(lists) < 2: return next(iter(lists.values()), None)
    out = []
    for key, es in rows(lists.values()):
        ref = es[0]
        if ref is not None and all(e is not None and str(e) == str(ref) for e in es):
            out.append(ref); continue
        if all(isinstance(e, Switch) and e.axis == ref.axis for e in es):
            vals = dict.fromkeys(v for e in es for v in e.options)
            out.append(Switch(ref.axis, {v: join(axis, {w: e.options.get(v, []) for w, e in zip(lists, es)}) for v in vals}, key)); continue
        if all(e is not None and e.tag == ref.tag and e.tag in CONTAINERS and e.tag != 'AnalogClock' and str(e.but(kids=e.meta)) == str(ref.but(kids=ref.meta)) for e in es):
            out.append(ref.but(kids=ref.meta + join(axis, {v: e.content for v, e in zip(lists, es)}))); continue
        out.append(Switch(axis, {v: [e] for v, e in zip(lists, es) if e is not None}, key))
    return out


def group(canvas, *kids, key=None, **attrs):
    return E('Group', {'name': 'g', 'x': 0, 'y': 0, 'width': canvas[0], 'height': canvas[1], **attrs}, *kids, key=key)


def resolve(es, canvas, kinds, cuts=()):
    """Replaces the choices with WFF elements. kinds: {axis: 'list' | 'bool' | 'h24'}.
    cuts: positions of the complication slots, which a merged choice must not span."""
    merged, prev = [], None
    for e in es:
        last = merged[-1] if merged else None
        apart = last and any(prev < k < e.key[0] for k in cuts); prev = e.key[0]
        if isinstance(e, Switch) and isinstance(last, Switch) and e.axis == last.axis and not apart:
            merged[-1] = Switch(e.axis, {v: last.options.get(v, []) + e.options.get(v, []) for v in dict.fromkeys([*last.options, *e.options])}, last.key)
        else: merged.append(e)
    out = []
    for e in merged:
        if not isinstance(e, Switch):
            size = (e.attrs['width'], e.attrs['height']) if e.tag == 'Group' else canvas
            if e.tag in CONTAINERS and e.tag != 'AnalogClock':
                kids = resolve(e.content, size, kinds)
                if not kids and e.tag == 'Group' and not any(not isinstance(k, str) and k.tag.startswith('Part') for k in e.meta): continue
                if e.tag in ('Compare', 'Default'): kids = single(kids, size, always=True)
                e = e.but(kids=e.meta + kids)
            out.append(e); continue
        opts = {v: resolve(k, canvas, kinds) for v, k in e.options.items()}
        if kinds[e.axis] == 'h24':
            for v, kids in opts.items():
                cond = E('Transform', {'target': 'alpha', 'value': '[IS_24_HOUR_MODE] ? 255 : 0' if v else '[IS_24_HOUR_MODE] ? 0 : 255'})
                if kids: out.append(group(canvas, cond, *kids, key=e.key))
            continue
        tag = 'List' if kinds[e.axis] == 'list' else 'Boolean'
        opts = [E(tag + 'Option', {'id': v}, *single(k, canvas)) for v, k in opts.items() if k]
        if opts: out.append(E(tag + 'Configuration', {'id': e.axis}, *opts, key=e.key))
    return out


def single(kids, canvas, always=False):
    """An option accepts a single element only, and not another choice."""
    if not kids and not always: return []
    return kids if len(kids) == 1 and kids[0].tag in DIRECT else [group(canvas, *kids)]
