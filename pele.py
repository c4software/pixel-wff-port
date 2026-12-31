"""Reads the Pele format (.view / .defs / .css) of Google's watch faces."""
import re
from functools import lru_cache
from pathlib import Path


class Node:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.parent, self.kids = tag, attrs or {}, parent, []
        self.style = {}

    @property
    def id(self): return self.attrs.get('id')

    @property
    def classes(self): return self.attrs.get('class', '').split()

    def clone(self, parent=None):
        n = Node(self.tag, dict(self.attrs), parent)
        n.kids = [k.clone(n) for k in self.kids]
        return n

    def walk(self):
        yield self
        for k in self.kids:
            yield from k.walk()


TOKEN = re.compile(r'<!--.*?-->|<(/?)([\w-]+)((?:[^>"\']|"[^"]*"|\'[^\']*\')*?)(/?)>', re.S)
ATTR = re.compile(r'([\w.:-]+)\s*=\s*("[^"]*"|\'[^\']*\')')


def parse_markup(text):
    """Lenient parser: .defs files have several roots and missing spaces."""
    root = cur = Node('#root')
    for m in TOKEN.finditer(text):
        close, tag, attrs, selfclose = m.groups()
        if tag is None:
            continue
        if close:
            if cur.tag != tag:
                raise ValueError(f'unexpected </{tag}> tag inside <{cur.tag}>')
            cur = cur.parent
            continue
        n = Node(tag, {k: v[1:-1] for k, v in ATTR.findall(attrs)}, cur)
        cur.kids.append(n)
        if not selfclose:
            cur = n
    if cur is not root:
        raise ValueError(f'<{cur.tag}> is not closed')
    return root


COMPOUND = re.compile(r'([\w-]+|\*)?((?:[#.][\w-]+)*)$')


class Rule:
    def __init__(self, selector, props, order):
        self.parts, self.props = [], props
        a = b = c = 0
        for comp in selector.split():
            m = COMPOUND.match(comp)
            if not m:
                raise ValueError(f'unsupported selector: {selector}')
            tag = m[1] if m[1] != '*' else None
            ids = re.findall(r'#([\w-]+)', m[2]); cls = re.findall(r'\.([\w-]+)', m[2])
            a += len(ids); b += len(cls); c += bool(tag)
            self.parts.append((tag, ids, cls))
        self.key = (a, b, c, order)

    def matches(self, node):
        def one(part, n):
            tag, ids, cls = part
            return ((tag is None or n.attrs.get('#widget', n.tag) == tag or n.tag == tag)
                    and all(i == n.id for i in ids) and all(k in n.classes for k in cls))
        if not one(self.parts[-1], node):
            return False
        rest, n = self.parts[:-1], node.parent
        while rest and n:
            if one(rest[-1], n):
                rest = rest[:-1]
            n = n.parent
        return not rest


def media_ok(cond, env):
    """Evaluates "((A = x) or (A = null)) and (not (B = 1))" against env."""
    def test(m):
        val = env.get(m[1])
        return str(val is None if m[2] == 'null' else str(val) == m[2])
    expr = re.sub(r'\(\s*([\w:-]+)\s*=\s*([\w:-]+)\s*\)', lambda m: f'({test(m)})', cond).strip()
    if not re.fullmatch(r'(?:[()\s]|True|False|and\b|or\b|not\b)+', expr):
        raise ValueError(f'unsupported condition: {cond}')
    return eval(' '.join(expr.split()))


@lru_cache(None)
def css_tree(text):
    """Style sheet -> [('@media', condition, children) | (selectors, properties)]."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    out, i = [], 0
    while (m := re.compile(r'[\s}]*([^{}]+?)\s*\{').match(text, i)):  # stray "}" tolerated
        depth, j = 1, m.end()
        while depth and j < len(text):
            depth += {'{': 1, '}': -1}.get(text[j], 0); j += 1
        body, head, i = text[m.end():j - 1], m[1], j
        if head.startswith('@media'):
            out.append(('@media', head[6:], css_tree(body)))
            continue
        props = {k: v.strip().strip('"\'') for k, v in re.findall(r'([\w.-]+)\s*:\s*("[^"]*"|\'[^\']*\'|[^;]+)', body)}
        out.append(([s.strip() for s in head.split(',')], props))
    return out


def parse_css(tree, env, rules):
    for item in tree:
        if item[0] == '@media':
            if media_ok(item[1], env): parse_css(item[2], env, rules)
        else:
            rules += [Rule(sel, item[1], len(rules) + i) for i, sel in enumerate(item[0])]


INHERITED = ('fill', 'fill-opacity', 'font-family', 'font-size', 'text-anchor', 'text-transform', 'letter-spacing')
read = lru_cache(None)(lambda p: Path(p).read_text())
markup = lru_cache(None)(lambda p: parse_markup(read(p)))


def inside(root, path):
    """The path, provided it stays under root: file names come from the APK."""
    if not path.resolve().is_relative_to(root.resolve()): raise ValueError(f'path outside the assets: {path}')
    return path


class View:
    """Tree of a face, with symbols expanded and styles computed."""

    def __init__(self, assets, face, env):
        self.assets, self.dir, self.env = Path(assets), Path(assets) / face, env
        self.symbols, self.rules = {}, []
        parse_css(css_tree(read(Path(assets) / 'widgets/common_widget.css')), env, self.rules)
        # Loaded separately by the Pele engine, before the view itself.
        self._links(markup(self.dir / 'widgets/widget.defs'), self.dir / 'widgets')
        doc = markup(self.dir / 'main.view')
        self._links(doc, self.dir)
        self.index = {}
        for r in self.rules:
            tag, ids, cls = r.parts[-1]
            self.index.setdefault(('#', ids[0]) if ids else ('.', cls[0]) if cls else ('', tag), []).append(r)
        self.root = next(n for n in doc.kids if n.tag == 'WatchView').clone()
        self._expand(self.root)
        for i, n in enumerate(self.root.walk()): n.ord = i
        self.cascade(self.root, {})

    def _links(self, node, base):
        for n in node.walk():
            if n.tag != 'link':
                continue
            if n.attrs['rel'] == 'stylesheet':
                parse_css(css_tree(read(inside(self.assets, base / n.attrs['href']))), self.env, self.rules)
            else:
                for s in markup(inside(self.assets, base / n.attrs['href'])).kids:
                    for d in s.walk():  # some symbols define others in their own <defs>
                        if d.tag == 'symbol': self.symbols[d.id] = d

    def _expand(self, node):
        node.kids = [k for k in node.kids if k.tag != 'defs']
        for k in node.kids:
            sym = self.symbols.get(k.tag)
            if sym and '#widget' not in k.attrs:
                k.attrs['#widget'] = k.tag
                k.attrs['class'] = ' '.join(k.classes + sym.classes)
                k.kids = [c.clone(k) for c in sym.kids] + k.kids
            self._expand(k)

    def cascade(self, node, inherited):
        style = dict(inherited)
        keys = [('#', node.id), ('', node.tag), ('', node.attrs.get('#widget')), ('', None)] + [('.', c) for c in node.classes]
        rules = {id(r): r for k in keys for r in self.index.get(k, ())}.values()
        for r in sorted((r for r in rules if r.matches(node)), key=lambda r: r.key):
            style.update(r.props)
        style.update({k: v for k, v in node.attrs.items() if k not in ('id', 'class', '#widget')})
        node.own = {k for k, v in style.items() if v is not inherited.get(k) and v != 'inherit'}  # neither inherited nor "inherit"
        for k, v in style.items():
            if v == 'inherit' and k in inherited: style[k] = inherited[k]
        node.style, node.states = style, {}
        for k in node.kids:
            self.cascade(k, {p: style[p] for p in INHERITED if p in style})

    def restyle(self, node, classes):
        """Copy of a widget with extra classes, as the engine adds them depending on its content."""
        n = node.clone(node.parent)
        for a, b in zip(n.walk(), node.walk()): a.ord = b.ord
        n.attrs['class'] = ' '.join(node.classes + classes)
        up = node.parent.style if node.parent else {}
        self.cascade(n, {p: up[p] for p in INHERITED if p in up})
        return n


def length(expr, ref, after=0):
    """"50%-88" -> pixels, for a reference dimension; "$" = end of the previous element."""
    total = 0.0
    for sign, num, pct, prev in re.findall(r'([+-]?)\s*(?:([\d.]+)(%?)|(\$))', str(expr)):
        v = after if prev else float(num) * (ref / 100 if pct else 1)
        total += -v if sign == '-' else v
    return total
