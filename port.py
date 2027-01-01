#!/usr/bin/env python3
"""Converts the "Pele" faces of the Google Pixel Watch Faces APK into Watch Face Format APKs.

  ./port.py google.apk scanalog modular     # -> build/scanalog/scanalog.apk, build/modular_default/…
  ./port.py google.apk all

Everything (images, fonts, strings, colours) is read from the APK you provide; nothing is bundled here.
The resulting APKs contain Google resources: personal use only, do not publish them.
"""
import argparse, math, os, re, shutil, subprocess, sys, tempfile, zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr
from apk import Apk, choose, find, fixed_colors, palettes, tube_colors
from complications import Complication, arc_span
from fonts import prepare
from pele import View, inside
from png import mask_to_alpha
from render import Ctx, Renderer, apply
from tree import COLORS, E, group, join, join_ambient, join_colors, resolve

HERE = Path(__file__).resolve().parent
SDK = Path(os.environ.get('ANDROID_HOME') or Path.home() / 'Android/Sdk')
PHOTOS = {'artwork': ({'': 'Artwork', 'fr': 'Œuvre'}, 'MULTIPLE')}
IMAGE, TAPS, HALO, WFF, MAX_SLOTS = 'pixel-wff-tools', 'taps', 'halo', 5, 9  # the schema says 8 slots, but the watch accepts 9
CONSTANT = {'black': '#FF000000', 'white': '#FFFFFFFF', 'color-black': '#FF000000', 'color-white': '#FFFFFFFF', 'none': '#00000000'}
TYPES = {3: 'SHORT_TEXT', 5: 'RANGED_VALUE', 6: 'MONOCHROMATIC_IMAGE', 7: 'SMALL_IMAGE', 13: 'GOAL_PROGRESS', 14: 'WEIGHTED_ELEMENTS'}
SYSTEM = {1: 'WATCH_BATTERY', 2: 'DATE', 3: 'TIME_AND_DATE', 4: 'STEP_COUNT', 5: 'WORLD_CLOCK', 6: 'APP_SHORTCUT',
          7: 'UNREAD_NOTIFICATION_COUNT', 9: 'NEXT_EVENT', 12: 'SUNRISE_SUNSET', 13: 'DAY_OF_WEEK',
          14: 'FAVORITE_CONTACT', 16: 'DAY_AND_DATE'}
# Text that Google's Java code writes into the view: (ids of the node, then of an ancestor) -> resource.
STATIC = {('bedtime-text-arc', None): 'bedtimemode_bedtime_label', ('title', 'live'): 'expedition_style_seconds_indices_name',
          ('title', 'hours'): 'expedition_style_hours_minutes_label_name', ('tachymeter-label', None): 'chronograph_bezel_style_tachymeter',
          ('telemeter-label', None): 'chronograph_bezel_style_telemeter'}
LAYOUT, HIDE = 'COMPLICATIONS_LAYOUT_STYLES', 'hideSimpleComplications'


def run(*a, **k):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, **k)
    if r.returncode: raise RuntimeError(f'failed: {a[0]}\n{r.stdout[-3000:]}{r.stderr[-3000:]}')
    return r.stdout


def docker(*a, mounts=()):
    vols = [x for src, dst in mounts for x in ('-v', f'{src}:{dst}')]
    return run('docker', 'run', '--rm', '--init', '--network', 'none', '--user', f'{os.getuid()}:{os.getgid()}',
               '-e', 'HOME=/tmp', *vols, IMAGE, *a)


def checked(xml):
    """Copies of a face that the validator can read. The schema caps a palette at 5 colours and a face at 8 slots, and
    rejects nested slots; the watch does not. So check the face without the other slots, then those slots on their own."""
    def face():
        root = ElementTree.fromstring(xml)
        for o in root.iter('ColorOption'): o.set('colors', ' '.join(o.get('colors').split()[:5]))
        return root, root.find('Scene')
    root, scene = face(); own = scene.findall('ComplicationSlot'); extra = own[8:]
    for slot in extra: scene.remove(slot)
    for parent in [p for g in scene.findall('Group') if g.get('name') in (TAPS, HALO) for p in g.iter()]:
        for slot in parent.findall('ComplicationSlot'):
            extra.append(slot); at = list(parent).index(slot); parent.remove(slot)
            parent.insert(at, ElementTree.fromstring('<PartDraw x="0" y="0" width="1" height="1"><Rectangle x="0" y="0" width="1" height="1"><Fill color="#FF000000"/></Rectangle></PartDraw>'))
    yield root
    for i in range(0, len(extra), 8):
        root, scene = face()
        for o in root.iter('ListOption'): o.attrib.pop('complicationSlotIds', None)
        for e in list(scene): scene.remove(e)
        for k, slot in enumerate(extra[i:i + 8]): slot.set('slotId', str(k)); scene.append(slot)
        yield root


def validate(files):
    """Google's official validator. It exits with 0 even on failure, so read its verdict."""
    def one(f):
        with tempfile.TemporaryDirectory() as tmp:
            copies = list(checked(f.read_text()))
            for i, root in enumerate(copies): ElementTree.ElementTree(root).write(Path(tmp) / f'{i}.xml', 'utf-8', True)
            out = docker('sh', '-c', f'for f in /w/*.xml; do java -jar /opt/wff-validator.jar {WFF} $f 2>&1; done', mounts=[(tmp, '/w:ro')])
        return [] if out.count('PASSED') == len(copies) and 'FAILED' not in out else [l for l in out.splitlines() if 'SEVERE' in l or 'FAILED' in l] or [out[-500:]]
    with ThreadPoolExecutor(4) as pool: return list(pool.map(one, files))


def slug(v): return re.sub(r'\W', '_', v)


def argb(c, alpha=255):
    c = c.upper() if len(c) == 9 else '#FF' + c[1:].upper()
    return f'#{round(int(c[1:3], 16) * alpha / 255):02X}{c[3:]}'


class Port:
    def __init__(self, apk, assets, face, defs, src):
        self.apk, self.face, self.assets = apk, face, Path(assets)
        self.images, self.fonts, self.strings, self.skipped, self.paths = {}, {}, {}, set(), {}
        meta = apk.xml(f'xml/watch_face_{face}')
        self.slots = {int(apk.deref(s[1]['slotId'])[1]): s for s in find(meta, 'ComplicationSlot')}
        self.css = (self.assets / face / 'main.css').read_text()
        # Colours, and style variants that depend on the chosen palette.
        self.options = []
        setting = next(find(meta, 'ColorUserStyleSetting'), None)
        self.color_title = None
        if setting:
            self.default_color = int(setting[1].get('defaultOptionIndex', 0))
            if parent := setting[1].get('parent'): setting = apk.xml(apk.res[parent[1:]]['name'])  # palette shared between faces
            title = setting[1].get('displayName') or next(find(setting, 'ColorUserStyleSetting'), setting)[1].get('displayName', '')
            self.color_title = self.apk.deref(title)[0]
            wanted = set(re.findall(r'colorway_mapping_id = (\w+)', self.css))
            defs = choose(defs, face, wanted)
            for i, o in enumerate(find(setting, 'ColorOption')):
                key = apk.deref(o[1]['id'])[0]
                if key in defs: self.options.append((i, apk.deref(o[1]['displayName'])[0], defs[key][0], defs[key][1] if defs[key][1] in wanted else 'Default'))
                else: self.skipped.add(f'palette not found: {key}')
        # The watch ignores a palette with a single entry: hard-code its colours instead.
        alone = self.options.pop()[2] if len(self.options) == 1 else None
        self.constant = CONSTANT | {f'color-{chr(97 + i)}': argb(c) for i, c in enumerate([] if self.options else alone or fixed_colors(src, face) or [])}
        self.variants = list(dict.fromkeys(v for *_, v in sorted(self.options, key=lambda o: o[0] != self.default_color))) or ['Default']
        # Settings: layout, lists, toggles. {id: (kind, title, [(option id, CSS value, title, complications)], default)}
        self.axes = {}
        for st in find(meta, 'UserStyleSchema'):
            for tag, a, kids in st[2]:
                if tag == 'ColorUserStyleSetting': continue
                name, title = apk.deref(a['id'])[1], apk.deref(a['displayName'])[0]
                if tag == 'BooleanUserStyleSetting':
                    self.axes[name] = ('bool', title, [('TRUE', 'true', None, None), ('FALSE', 'false', None, None)], a.get('defaultBoolean', 'true').upper()); continue
                opts = []
                for o in kids:
                    v = slug(apk.deref(o[1]['id'])[1])
                    opts.append((v, v, apk.deref(o[1]['displayName'])[0], [int(apk.deref(s[1]['complicationSlotId'])[1]) for s in o[2] if s[1].get('enabled') == 'true']))
                self.axes[name] = ('list', title, opts, opts[int(a.get('defaultOptionIndex', 0))][0])
        self.h24 = True
        self.views, self.token = {}, {}
        self.tubes = tube_colors(src, face) if face == 'tubes' else None

    # ---- resources --------------------------------------------------------
    def image(self, href):
        name = slug(f'{self.face}_{Path(href).stem}').lower()
        self.images[name] = inside(self.assets, self.assets / self.face / href if not href.startswith('./Resources') else self.assets / href.split('/', 2)[2])
        return name

    def svg(self, body, box):
        name = self.paths.setdefault((body, box), f'{self.face}_path{len(self.paths)}')
        self.images[name] = (body, box)
        return name

    def path(self, d, rule, box): return self.svg(f'<path d={quoteattr(d)} fill="#fff" fill-rule={quoteattr(rule)}/>', box)

    def pills(self, n):
        """Weave pattern. A native widget of Google's colours and enlarges each dash by its distance to a focus that
        follows the wrist. Here the pattern is drawn in several colours and sizes, each one visible in a ring around the
        focus, and two neighbouring rings fade into each other."""
        S, widget = self.size, next(k for k in n.walk() if k.tag == 'DistanceColorAndScale')
        reach, grow = (float(widget.attrs[f'DistanceColorAndScale.{k}']) for k in ('influence-diameter', 'scale-factor'))
        root = n
        while root.parent: root = root.parent
        tilt = next(k.attrs for k in root.walk() if k.id == 'imuDataHandler')
        offset, sense = (float(tilt[f'IMUDataHandler.tilt_{k}_degrees']) for k in ('offset', 'sensitivity'))
        def pattern(scale):
            body = ''
            for g in n.walk():
                if 'g-tubes' in g.classes:
                    at = re.sub(r'scale\(.*?\)', f'scale({scale:.3f})', re.sub(r'translate\(([\d.]+), ([\d.]+)\)', r'translate(\1 \2)', g.attrs['transform']))
                    body += f'<g transform={quoteattr(at)}>' + ''.join('<rect fill="#fff" ' + ' '.join(f'{k}={quoteattr(r.attrs[k])}' for k in ('opacity', 'width', 'height', 'x', 'y', 'rx', 'ry')) + '/>' for r in g.kids) + '</g>'
            return E('Image', {'resource': self.svg(body, (0, 0, S, S))})
        # A palette cannot be used as a gradient, and the watch spaces the colours of a gradient evenly: each ring has its
        # own colour, and the fading between rings makes the gradient. Both laws (third colour reached at 545 pixels, and
        # size) were measured on Google's preview of this face.
        # The watch clips each layer to its group, which therefore needs a margin for the movement: half a screen.
        size, m, last, step = 2 * S, S // 2, 6, 545 / 6
        frame, rings = {'x': 0, 'y': 0, 'width': size, 'height': size}, []
        for i in range(last + 1):
            scale = 1 + grow * max(0, 1 - i * step / reach) ** 1.65
            at, part = divmod(i * 100 // 3, 100) if i < last else (1, 100)
            cols = [f'{c[at]}~{c[at + 1]}~{part}' for c in (self.tubes[v][0] for v in self.variants)]
            shades = ['#00FFFFFF'] * i + ['#FFFFFFFF'] + ['#00FFFFFF'] * (i < last); n_ = len(shades) - 1
            rings.append(E('Group', {'name': 'ring', **frame, 'blendMode': 'PLUS'},
                           E('PartImage', {'x': m, 'y': m, 'width': S, 'height': S, 'tintColor': '|'.join(cols)}, pattern(scale), key=(0, 0)),
                           E('PartDraw', {**frame, 'renderMode': 'MASK'}, E('Gyro', self.sway(m, offset, sense)), E('Rectangle', frame, E('Fill', {'color': '#FFFFFFFF'},
                             E('RadialGradient', {'centerX': S, 'centerY': S, 'radius': step * n_, 'colors': ' '.join(shades), 'positions': ' '.join(f'{k / n_:.4g}' for k in range(n_ + 1))})))), key=(i, 0)))
        return [E('Group', {'name': 'g', 'x': -m, 'y': -m, 'width': size, 'height': size}, *rings, key=(n.ord, 0))]

    @staticmethod
    def sway(m, offset, sense):
        """Movement of the Weave focus: centred when the watch is tilted by the offset, at the edge one "sensitivity"
        further. The engine gives 9 times the acceleration of each axis, not an angle."""
        g = 9 * 9.81
        full, rest = g * math.sin(math.radians(sense)), g * math.sin(math.radians(-offset))
        return {'x': f'{m / full:.4g} * clamp([ACCELEROMETER_ANGLE_X], {-full:.4g}, {full:.4g})',
                'y': f'{m / full:.4g} * clamp([ACCELEROMETER_ANGLE_Y] - {rest:.4g}, {-full:.4g}, {full:.4g})'}

    def cover(self, es):
        """Reveal: the resting screen, opaque, over the complications. A tap fades it out, the next one brings it back.
        The watch sends a tap to a single element, so one animated mask drives everything."""
        S, n = self.size, 8
        veil = [self.svg(f'<rect width="8" height="8" fill="#fff" fill-opacity="{i / n}"/>', (0, 0, 8, 8)) for i in range(n + 1)]
        # The first tap plays the second sequence; until then the watch shows the thumbnail.
        play = [E('SequenceImages', {'frameRate': 30, 'loopCount': 1}, *(E('Image', {'resource': v}) for v in way)) for way in (veil, veil[::-1])]
        full = {'x': 0, 'y': 0, 'width': S, 'height': S}
        return [group((S, S), E('PartDraw', full, E('Rectangle', full, E('Fill', {'color': '#FF000000'})), key=(-1, 0)), *es,
                      E('PartAnimatedImage', {**full, 'renderMode': 'MASK'}, E('Thumbnail', {'resource': veil[-1]}),
                        E('AnimationController', {'play': 'TAP', 'beforePlaying': 'THUMBNAIL', 'afterPlaying': 'DO_NOTHING'}),
                        E('AnimatedImages', {'change': 'TAP'}, *play), key=(10 ** 6, 0)), key=(10 ** 6, 0))]

    def font(self, family, tight=0):
        name = slug(family + (f'_t{tight}' if tight else '')).lower()
        self.fonts[name] = inside(self.assets, self.assets / 'fonts' / f'{family}.ttf'), tight
        return name

    def string(self, name):
        self.strings[name] = self.apk.strings(f'string/{name}')
        return name

    def static(self, n):
        for (node, above), res in STATIC.items():
            up = n
            while up and up.id != above: up = up.parent
            if n.id == node and (above is None or up): return self.string(res)

    # ---- combinations -----------------------------------------------------
    def view(self, combo, h24, variant, rest=False):
        env = {'theme': 1, 'time_format_24_hours': int(h24) if 'time_format_24_hours' in self.css else 1, 'colorway_mapping_id': variant, **dict(combo)}
        key = rest, tuple(sorted(env.items()))
        if key not in self.views:
            v = self.views[key] = View(self.assets, self.face, env)
            if self.tubes:  # colours that the Java code applies afterwards to the hands and halos
                paint = dict(zip(('hour-hand', 'minute-hand', 'hour-hand-aod', 'minute-hand-aod', 'hand-inner', '1', '2'), self.tubes[variant][1]))
                for n in v.root.walk():
                    name = (n.id or '').replace('hour-hand-inner', 'hand-inner').replace('minute-hand-inner', 'hand-inner').replace('hand-inner-aod', 'hand-inner')
                    name = re.sub(r'^auxiliary-image-(\d)(-aod)?$', r'\1', name) if n.tag == 'image' else name
                    if name in paint: n.attrs['fill'] = n.style['fill'] = paint[name]
            if rest:  # Reveal: large time, complications put away
                for n in v.root.walk():
                    for a in n.kids:
                        if a.tag == 'animate' and a.style.get('begin') == HIDE and 'to' in a.style:
                            name = a.attrs['attributeName']; n.style[name] = a.style['to']; n.own = {*n.own, name}
        return self.views[key]

    def merged(self, draw, canvas, h24s=(True, False)):
        """draw(combo, h24, variant, ambient) -> [elements] or None; returns the tree merged over all settings."""
        def level(axes, combo):
            if axes:
                name = axes[0]
                return join(slug(name), {o[0]: level(axes[1:], combo + ((name, o[1]),)) for o in self.axes[name][2]})
            by = {}
            for h in h24s:
                self.h24 = h
                states = [[draw(combo, h, v, amb) for v in self.variants] for amb in (False, True)]
                if states[0][0] is None: return None
                by[h] = join_ambient(*(join_colors(s) for s in states), canvas)
            return join('h24', by)
        return level(list(self.axes), ())

    def finish(self, es, canvas, cuts=()):
        es = resolve(es or [], canvas, {'h24': 'h24', **{slug(k): v[0] for k, v in self.axes.items()}}, cuts)
        for e in es:
            for k in e.walk():
                for a in COLORS:
                    if a in k.attrs: k.attrs[a] = self.paint(k.attrs[a])
                k._xml = None
        return es

    def paint(self, v):
        c, _, alpha = v.partition('@')
        if v.startswith('['): return v
        if '|' in v or '~' in v or re.fullmatch('color-[a-f]', c) and c not in self.constant: return f'[CONFIGURATION.themeColor.{self.token.setdefault(v, len(self.token))}]'
        c = self.constant.get(c, c)
        if re.fullmatch(r'#([0-9a-fA-F]{2}){3,4}', c): return argb(c, int(alpha or 255))
        raise ValueError(f'unsupported colour: {v}')

    def palette(self, cols, variant):
        """Colours of an option, in the order the face uses them."""
        out = []
        for token in self.token or {'color-a': 0}:
            names = token.split('|'); c = names[self.variants.index(variant)] if len(names) > 1 else token
            c, _, alpha = c.partition('@')
            def value(c): return argb(cols[min(ord(c[-1]) - 97, len(cols) - 1)] if re.fullmatch('color-[a-f]', c) else CONSTANT.get(c, c), int(alpha or 255))
            if '~' in c:  # "a~b~30": 30 % of the way from a to b
                a, b, part = c.split('~'); a, b = value(a), value(b)
                c = '#' + ''.join(f'{round(int(a[i:i + 2], 16) * (1 - int(part) / 100) + int(b[i:i + 2], 16) * int(part) / 100):02X}' for i in (1, 3, 5, 7))
            else: c = value(c)
            # The watch updates a colour duplicated in the palette only once: make them differ by one unit.
            while c in out:
                blue = int(c[-2:], 16); c = c[:-2] + f'{(blue + (1 if blue < 255 else -1 - len(out))) & 255:02X}'
            out.append(c)
        return ' '.join(out)

    # ---- complications ----------------------------------------------------
    def groups(self):
        """A face has at most 9 slots: spread the layouts over as many faces as needed, merging the slots of
        two different layouts when they overlap."""
        if LAYOUT not in self.axes: return [(None, {k: [k] for k in self.slots})]
        def kind(i): return 'SMALL_IMAGE' in self.apk.deref(self.slots[i][1]['supportedTypes'])[1], self.bounds(i)[2] >= 200
        def overlap(a, b):
            (ax, ay, aw, ah), (bx, by, bw, bh) = self.bounds(a), self.bounds(b)
            inter = max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(0, min(ay + ah, by + bh) - max(ay, by))
            return inter / min(aw * ah, bw * bh)
        def pack(opts):
            merged = {}
            for o in opts:
                for i in sorted(o[3]):
                    if any(i in m for m in merged.values()): continue
                    home = next((k for k, m in merged.items() if not set(m) & set(o[3]) and kind(k) == kind(i) and all(overlap(i, j) > .6 for j in m)), None)
                    if home is None: merged[i] = [i]
                    else: merged[home].append(i)
            return merged
        out = []
        for o in self.axes[LAYOUT][2]:
            if out and len(pack(out[-1] + [o])) <= MAX_SLOTS: out[-1].append(o)
            else: out.append([o])
        return [(g, pack(g)) for g in out]

    def bounds(self, idx):
        b = next(find(self.slots[idx], 'ComplicationSlotBounds'))[1]
        l, t, r, d = (float(b[k]) for k in ('left', 'top', 'right', 'bottom'))
        return l, t, r - l, d - t

    def slot(self, sid, members, found, halo=False):
        """One WFF slot, for one or more Google complications that are never shown together; or only the shadow behind it."""
        def pick(combo, h24=True, v=None, amb=False):
            here = found[combo, h24, v or self.variants[0], amb]
            return next(((i, *here[i]) for i in members if i in here), None)
        seen = [p for (combo, *_), here in found.items() if (p := pick(combo))]
        if not seen: return None
        n, c = seen[0][1:]; kind = n.attrs['#widget']; S = self.size
        rects = [Renderer.place(p[1].style, p[2]) for p in seen]
        orbit = any(p[2].dyn for p in seen)
        if halo:
            shadow = lambda p: Complication.child(p[1], 'background-image') if kind == 'ComplicationBulb' and not orbit else None
            if not shadow(seen[0]) or 'href' not in shadow(seen[0]).style: return None
            rects = [Renderer.place(shadow(p).style, replace(p[2], x=x, y=y, w=w, h=h)) for p, (x, y, w, h) in zip(seen, rects)]
        if kind == 'ComplicationArc' or orbit: x = y = 0; w = h = S
        else:
            if kind == 'ComplicationLinear': rects += [self.bounds(i) for i in members]
            m = 5 if kind == 'ComplicationBulb' else 0  # ring strokes extend slightly beyond the frame
            if kind == 'ComplicationLinear' and 'left' not in Complication.child(n, 'linear-content').style.get('anchor', ''): rects = [(x + w / 2 - max(w, 200) / 2, y, max(w, 200), h) for x, y, w, h in rects]
            x, y = math.floor(min(r[0] for r in rects)) - m, math.floor(min(r[1] for r in rects)) - m
            w, h = math.ceil(max(r[0] + r[2] for r in rects)) + m - x, math.ceil(max(r[1] + r[3] for r in rects)) + m - y
        lead = next((i for i in members if i in self.default_slots), members[0]); a = self.slots[lead][1]
        wanted = self.apk.deref(a['supportedTypes'])[1].split('|')
        types = [t for t in wanted if t in TYPES.values()]
        policy = {'defaultSystemProvider': SYSTEM[int(a['systemDataSourceFallback'])], 'defaultSystemProviderType': TYPES[int(a['systemDataSourceFallbackDefaultType'])]}
        for rank in ('primary', 'secondary'):
            if (t := TYPES.get(int(a.get(f'{rank}DataSourceDefaultType', 0)))) in types and a.get(f'{rank}DataSource'):
                policy |= {f'{rank}Provider': a[f'{rank}DataSource'], f'{rank}ProviderType': t}
        canvas, faces = (w, h), []
        for t in types:
            def draw(combo, h24, v, amb):
                if not (p := pick(combo, h24, v, amb)): return [] if halo or amb and pick(combo, h24, v) else None
                r = Complication(self, canvas); r.halo = halo; c = p[2]
                shift = lambda s: (s[0], s[1] - x, s[2] - y, s[3]) if s[0] == 'rot' else s
                return r.faces(p[1], replace(c, m=(c.m[0], c.m[1] - x, c.m[2] - y), dyn=tuple(map(shift, c.dyn))), kind, t, self.view(combo, h24, v))
            body = self.finish(self.merged(draw, canvas, (True,)), canvas)
            if body: faces.append(E('Complication', {'type': t}, group(canvas, *body)))
        if kind == 'ComplicationArc':
            # The watch clips the content to this shape, whose width/height is the OUTER edge.
            rx, ry, d, _ = rects[0]; start, sweep = arc_span(n.style)
            outer = min(S, d + 44)
            shape = E('BoundingArc', {'centerX': rx + d / 2, 'centerY': ry + d / 2, 'width': outer, 'height': outer, 'startAngle': start - 4, 'endAngle': start + sweep + 4, 'thickness': (outer - d) / 2 + 26})
        elif orbit:  # it turns with the hand: its shape is the ring it travels along
            turn = next(s for s in seen[0][2].dyn if s[0] == 'rot'); rx, ry, rw, rh = rects[0]
            r, half = math.hypot(rx + rw / 2 - turn[1], ry + rh / 2 - turn[2]), max(rw, rh) / 2 + 4
            self.orbits[sid] = (turn, apply(seen[0][2].m, rx + rw / 2, ry + rh / 2), (rw, rh))
            shape = E('BoundingArc', {'centerX': turn[1], 'centerY': turn[2], 'width': 2 * (r + half), 'height': 2 * (r + half), 'startAngle': 0, 'endAngle': 359.5, 'isRoundEdge': 'TRUE', 'thickness': 2 * half})
        else: shape = E('BoundingBox', {'x': 0, 'y': 0, 'width': w, 'height': h})
        return E('ComplicationSlot', {'slotId': sid, 'x': x, 'y': y, 'width': w, 'height': h, 'supportedTypes': ' '.join(types + ['EMPTY']),
                                      'displayName': self.string(self.apk.deref(a['name'])[0]),
                                      'isCustomizable': 'FALSE' if a.get('fixedComplicationDataSource') == 'true' else 'TRUE'},
                 E('DefaultProviderPolicy', policy), shape, *faces, E('Complication', {'type': 'EMPTY'}), key=(n.ord, 0))

    @staticmethod
    def tap(slot, box=None):
        """Empty copy of a slot, moved to the given box, which only gets the taps."""
        clear = E('PartDraw', {'x': 0, 'y': 0, 'width': 1, 'height': 1, 'alpha': 0}, E('Rectangle', {'x': 0, 'y': 0, 'width': 1, 'height': 1}, E('Fill', {'color': '#00000000'})))
        kids = [k.but(kids=[clear]) if k.tag == 'Complication' and k.kids else k for k in slot.kids]
        if not box: return slot.but(kids=kids)
        x, y, w, h = map(round, box)
        kids = [E('BoundingOval', {'x': 0, 'y': 0, 'width': w, 'height': h}) if k.tag.startswith('Bounding') else k for k in kids]
        return slot.but({**slot.attrs, 'x': x, 'y': y, 'width': w, 'height': h}, kids)

    def sectors(self, made, step=3):
        """Taps of the slots that turn with the minute hand: the shape of a slot cannot move, so use one copy every few minutes."""
        def at(sid, minute):
            (_, px, py, _), (x, y), (w, h) = self.orbits[sid]
            dx, dy = apply((6 * minute, 0, 0), x - px, y - py)
            return self.tap(made[sid], (px + dx - w / 2, py + dy - h / 2, w, h))
        ends = range(step, 61, step)
        return E('Condition', None, E('Expressions', None, *(E('Expression', {'name': f'm{m}'}, f'[MINUTE] < {m}') for m in ends)),
                 *(E('Compare', {'expression': f'm{m}'}, *(at(sid, m - step / 2) for sid in self.orbits if sid in made)) for m in ends))

    # ---- documents --------------------------------------------------------
    def watchface(self, layouts, slots):
        full = self.axes.get(LAYOUT)
        if layouts:
            ids = [o[0] for o in layouts]
            default = full[3] if full[3] in ids else max(layouts, key=lambda o: len(o[3]))[0]
            self.axes[LAYOUT] = (*full[:2], layouts, default)
            self.default_slots = next(o[3] for o in layouts if o[0] == default)
        else: self.default_slots = list(self.slots)
        root = self.view(tuple((k, v[2][0][1]) for k, v in self.axes.items()), True, self.variants[0]).root
        scaler = next((n for n in root.walk() if n.id == 'unified-view-scaler'), root)
        S = self.size = int(float(scaler.style.get('width', 480))) if '%' not in scaler.style.get('width', '480') else 480
        found, hides = {}, HIDE in self.css

        def draw(combo, h24, v, amb):
            r = Renderer(self, (S, S)); es = r.node(self.view(combo, h24, v, hides and amb).root, Ctx(0, 0, S, S, amb))
            found[combo, h24, v, amb] = {} if hides and amb else r.found
            return es + self.cover(Renderer(self, (S, S)).node(self.view(combo, h24, v, True).root, Ctx(0, 0, S, S))) if hides and not amb else es
        self.token = {}
        scene = self.merged(draw, (S, S))
        scene = self.finish(scene, (S, S), sorted({n.ord for here in found.values() for n, _ in here.values()}))
        order = {id(e): (e.key or (0, 0)) for e in scene}
        self.orbits = {}
        made = {sid: self.slot(sid, m, found) for sid, m in slots.items()}
        made = {k: v for k, v in made.items() if v}
        # Slots go directly into the scene; each one comes after the elements that precede it in the view.
        for e in sorted(made.values(), key=lambda e: e.key):
            at = next((i for i, x in enumerate(scene) if x.tag != 'ComplicationSlot' and order.get(id(x), (0, 0)) > e.key), len(scene))
            scene.insert(at, e)
            # The watch clips a slot to its shape, which also gets the taps: draw the shadow, which is wider, in another one.
            if halo := self.slot(e.attrs['slotId'], slots[e.attrs['slotId']], found, True):
                scene.insert(at, E('Group', {'name': HALO, 'x': 0, 'y': 0, 'width': S, 'height': S}, halo))
        # A slot nested in a group is not counted as one more slot, but a tap on it still opens its complication.
        # So put empty copies of the slots on top where the slots themselves do not get the right taps.
        taps = [self.tap(e) for e in made.values()] if hides else [self.sectors(made)] if self.orbits else []
        if taps: scene.append(E('Group', {'name': TAPS, 'x': 0, 'y': 0, 'width': S, 'height': S}, *taps))
        conf = []
        if self.options:
            if not self.color_title: self.strings['color_style_name'] = {'': 'Color', 'fr': 'Couleur'}
            conf.append(E('ColorConfiguration', {'id': 'themeColor', 'displayName': self.string(self.color_title) if self.color_title else 'color_style_name', 'defaultValue': self.default_color if any(o[0] == self.default_color for o in self.options) else self.options[0][0]},
                          *(E('ColorOption', {'id': i, 'displayName': self.string(t), 'colors': self.palette(c, v)}) for i, t, c, v in self.options)))
        elif self.token: raise ValueError(f'colours without a palette: {list(self.token)}')
        for name, (genre, title, opts, default) in self.axes.items():
            if genre == 'bool': conf.append(E('BooleanConfiguration', {'id': slug(name), 'displayName': self.string(title), 'defaultValue': default}))
            elif len(opts) > 1 or name == LAYOUT and opts[0][3]:
                conf.append(E('ListConfiguration', {'id': slug(name), 'displayName': self.string(title), 'defaultValue': default}, *(
                    E('ListOption', {'id': o[0], 'displayName': self.string(o[2]), 'complicationSlotIds': ' '.join(str(k) for k in made if set(slots[k]) & set(o[3])) or None}) for o in opts)))
        for name, (title, kind) in PHOTOS.items():
            if f'CONFIGURATION.{name}]' in ''.join(map(str, scene)):
                self.strings[name] = title; conf.append(E('PhotosConfiguration', {'id': name, 'displayName': name, 'configType': kind}))
        out = E('WatchFace', {'width': S, 'height': S, 'clipShape': 'CIRCLE'},
                E('Metadata', {'key': 'CLOCK_TYPE', 'value': 'ANALOG' if any(k in ' '.join(map(str, scene)) for k in ('AnalogClock', 'HOUR_0_11_MINUTE')) else 'DIGITAL'}),
                E('Metadata', {'key': 'PREVIEW_TIME', 'value': '10:09:36'}), E('UserConfigurations', None, *conf) if conf else '',
                E('Scene', {'backgroundColor': '#FF000000'}, *scene))
        if full: self.axes[LAYOUT] = full
        return '<?xml version="1.0" encoding="utf-8"?>\n' + str(out)

    def build(self, out, package, label, xml):
        shutil.rmtree(out, ignore_errors=True)
        res = out / 'res'
        for d in ('raw', 'xml', 'values', 'font', 'drawable-nodpi'): (res / d).mkdir(parents=True)
        (res / 'raw/watchface.xml').write_text(xml)
        (res / 'xml/watch_face_info.xml').write_text(str(E('WatchFaceInfo', None, E('Preview', {'value': '@drawable/preview'}),
            E('Category', {'value': 'CATEGORY_EMPTY'}), E('AvailableInRetail', {'value': 'false'}),
            E('MultipleInstancesAllowed', {'value': 'true'}), E('Editable', {'value': 'true'}))))
        own = HERE / f'screenshots/{out.name}.png'  # Google has no preview for a split face: use its screenshot instead
        (res / 'drawable-nodpi/preview.png').write_bytes(own.read_bytes() if out.name != self.face and own.exists() else self.apk.zip.read(self.apk.file(f'drawable/preview_{self.face}')))
        used = set(re.findall(r'[rR]esource="(\w+)"', xml))
        for name, src in self.images.items():
            if name not in used: continue
            dst = res / f'drawable-nodpi/{name}.png'
            if isinstance(src, tuple):
                body, (x, y, w, h) = src
                svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="{x} {y} {w} {h}">{body}</svg>'
                run('rsvg-convert', '-o', dst, input=svg)
            else: dst.write_bytes(mask_to_alpha(src.read_bytes()))
        families = set(re.findall(r'family="(\w+)"', xml))
        for name, (src, tight) in self.fonts.items():
            if name in families: (res / f'font/{name}.ttf').write_bytes(prepare(src.read_bytes(), tight))
        locales = {}
        for name, vals in {**self.strings, 'face_label': label}.items():
            for loc, v in vals.items(): locales.setdefault(loc, {})[name] = v
        for loc, vals in locales.items():
            loc = re.sub(r'^(\w+)-r(\d+)$', r'b+\1+\2', loc)  # es-r419 -> b+es+419
            d = res / ('values' + (f'-{loc}' if loc else '')); d.mkdir(exist_ok=True)
            q = lambda v: escape(v).replace('\\', '\\\\').replace("'", "\\'").replace('"', '\\"')
            (d / 'strings.xml').write_text('<resources>' + ''.join(f'<string name="{k}">{q(v)}</string>' for k, v in vals.items()) + '</resources>')
        (out / 'AndroidManifest.xml').write_text(f'''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{package}"
  android:versionCode="1" android:versionName="1.0"><uses-sdk android:minSdkVersion="36" android:targetSdkVersion="36"/>
  <uses-feature android:name="android.hardware.type.watch"/>
  <application android:label="@string/face_label" android:hasCode="false">
    <property android:name="com.google.wear.watchface.format.version" android:value="{WFF}"/>
    <property android:name="com.google.wear.watchface.format.publisher" android:value="pixel-wff-port"/>
  </application></manifest>''')

    def labels(self, groups):
        """Name of each face; if there are several, followed by the word its layouts share ("Default", "Linear")."""
        base = self.apk.strings('string/' + self.apk.label(f'xml/watch_face_{self.face}'))
        if len(groups) == 1: return [('', base)]
        out = []
        for opts, _ in groups:
            names = [self.apk.strings(f'string/{o[2]}') for o in opts]
            word = os.path.commonprefix([n[''].split() for n in names])
            word = ' '.join(word) or names[0]['']
            out.append((slug(word).lower(), {loc: f'{v} · {word}' for loc, v in base.items()}))
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('apk', type=Path); p.add_argument('faces', nargs='+', help='face ids, or "all"')
    p.add_argument('--out', type=Path, default=HERE / 'build')
    p.add_argument('--package', default='local.pixelwff')
    p.add_argument('--sources', type=Path, help='already decompiled jadx sources')
    a = p.parse_args(); a.apk = a.apk.resolve(); a.out = a.out.resolve()
    number = lambda name: [int(x) for x in re.findall(r'\d+', name)]
    tools = max((d.parent for d in SDK.glob('build-tools/*/aapt2')), key=lambda d: number(d.name), default=None)
    platform = max(SDK.glob('platforms/android-*/android.jar'), key=lambda f: number(f.parent.name), default=None)
    keystore = Path.home() / '.android/debug.keystore'
    if not zipfile.is_zipfile(a.apk): sys.exit(f'not an APK: {a.apk}')
    if not tools or not platform: sys.exit(f'Android SDK build-tools or platform not found in {SDK} (see README)')
    if not keystore.is_file(): sys.exit(f'missing debug key: {keystore} (see README)')
    if lost := [t for t in ('docker', 'java', 'rsvg-convert') if not shutil.which(t)]: sys.exit(f'missing tools: {", ".join(lost)} (see README)')
    if subprocess.run(['docker', 'image', 'inspect', IMAGE], capture_output=True).returncode: sys.exit(f'Docker is not running, or the image is missing: docker build -t {IMAGE} .')
    try: apk = Apk(a.apk, tools / 'aapt2')
    except subprocess.CalledProcessError as e: sys.exit(f'aapt2 cannot read {a.apk} (an .apkm bundle is not an APK)\n{e.stderr[-500:]}')
    cache = a.out / '_cache' / f'{a.apk.stat().st_size}-{int(a.apk.stat().st_mtime)}'
    cache.mkdir(parents=True, exist_ok=True)
    for old in cache.glob('partial-*'): shutil.rmtree(old, ignore_errors=True)
    partial = Path(tempfile.mkdtemp(prefix='partial-', dir=cache))  # moved into place once complete, so that an interrupted run is not reused
    if not (cache / 'assets').is_dir():
        apk.zip.extractall(partial, [n for n in apk.zip.namelist() if n.startswith('assets/')])
        if not list(partial.glob('assets/*/main.view')): shutil.rmtree(partial); sys.exit('no Pele watch face in this APK')
        (partial / 'assets').rename(cache / 'assets')
    assets, made = cache / 'assets', []
    known = sorted(d.parent.name for d in assets.glob('*/main.view'))
    faces = known if a.faces == ['all'] else a.faces
    if wrong := [f for f in faces if f not in known]: sys.exit(f'unknown faces: {", ".join(wrong)}\navailable: {", ".join(known)}')
    src = a.sources or cache / 'src'
    if not src.is_dir():
        if a.sources: sys.exit(f'no such directory: {src}')
        print('decompiling (jadx, container without network)…'); out = partial / 'src'; out.mkdir()
        # jadx returns an error as soon as one class fails: only reject a run that was killed, then judge by the palettes found.
        docker('sh', '-c', '/opt/jadx/bin/jadx --no-res -d /out /in.apk >/dev/null 2>&1; [ $? -lt 128 ]', mounts=[(a.apk, '/in.apk:ro'), (out, '/out')])
        if palettes(out): out.rename(src)
    shutil.rmtree(partial, ignore_errors=True)
    defs = palettes(src) if src.is_dir() else []
    if not defs: sys.exit('no palette found in the decompiled sources')
    for face in faces:
        port = Port(apk, assets, face, defs, src); groups = port.groups()
        for (suffix, label), (layouts, slots) in zip(port.labels(groups), groups):
            name = '_'.join(filter(None, (face, suffix))); out = a.out / name
            port.build(out, f'{a.package}.{name}', label, port.watchface(layouts, slots))
            made.append((name, out, port, len(slots), len(layouts or [1])))
    bad = 0
    for (name, out, port, slots, layouts), errors in zip(made, validate([m[1] / 'res/raw/watchface.xml' for m in made])):
        if errors: bad += 1; print(f'{name}: REJECTED by the WFF v{WFF} validator\n  ' + '\n  '.join(errors[:6])); continue
        run(tools / 'aapt2', 'compile', '--dir', out / 'res', '-o', out / 'res.zip')
        raw, final = out / 'raw.apk', out / f'{name}.apk'
        run(tools / 'aapt2', 'link', '-o', raw, '-I', platform, '--manifest', out / 'AndroidManifest.xml', out / 'res.zip')
        aligned = out / 'aligned.apk'; run(tools / 'zipalign', '-f', '4', raw, aligned)
        run(tools / 'apksigner', 'sign', '--ks', keystore, '--ks-pass', 'pass:android', '--out', final, aligned)
        print(f'{name}: OK, {final.stat().st_size // 1024} KiB, {len(port.options)} colours, {layouts} layouts, {slots} slots')
        for s in sorted(port.skipped): print('  not ported:', s)
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
