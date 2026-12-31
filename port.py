#!/usr/bin/env python3
"""Converts the "Pele" faces of the Google Pixel Watch Faces APK into Watch Face Format APKs.

  ./port.py google.apk scanalog modular     # -> build/scanalog/scanalog.apk, build/modular_default/…
  ./port.py google.apk all

Everything (images, fonts, strings, colours) is read from the APK you provide; nothing is bundled here.
The resulting APKs contain Google resources: personal use only, do not publish them.
"""
import argparse, math, os, re, shutil, subprocess, sys, tempfile, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr
from apk import Apk, choose, find, fixed_colors, palettes, tube_colors
from complications import Complication
from fonts import prepare
from pele import View, inside
from png import mask_to_alpha
from render import Ctx, Renderer
from tree import COLORS, E, group, join, join_ambient, join_colors, resolve

HERE = Path(__file__).resolve().parent
SDK = Path(os.environ.get('ANDROID_HOME') or Path.home() / 'Android/Sdk')
IMAGE, WFF, MAX_SLOTS = 'pixel-wff-tools', 5, 8
CONSTANT = {'black': '#FF000000', 'white': '#FFFFFFFF', 'color-black': '#FF000000', 'color-white': '#FFFFFFFF', 'none': '#00000000'}
TYPES = {3: 'SHORT_TEXT', 5: 'RANGED_VALUE', 6: 'MONOCHROMATIC_IMAGE', 7: 'SMALL_IMAGE', 13: 'GOAL_PROGRESS', 14: 'WEIGHTED_ELEMENTS'}
SYSTEM = {1: 'WATCH_BATTERY', 2: 'DATE', 3: 'TIME_AND_DATE', 4: 'STEP_COUNT', 5: 'WORLD_CLOCK', 6: 'APP_SHORTCUT',
          7: 'UNREAD_NOTIFICATION_COUNT', 9: 'NEXT_EVENT', 12: 'SUNRISE_SUNSET', 13: 'DAY_OF_WEEK',
          14: 'FAVORITE_CONTACT', 16: 'DAY_AND_DATE'}
# Text that Google's Java code writes into the view: (ids of the node, then of an ancestor) -> resource.
STATIC = {('bedtime-text-arc', None): 'bedtimemode_bedtime_label', ('title', 'live'): 'expedition_style_seconds_indices_name',
          ('title', 'hours'): 'expedition_style_hours_minutes_label_name', ('tachymeter-label', None): 'chronograph_bezel_style_tachymeter',
          ('telemeter-label', None): 'chronograph_bezel_style_telemeter'}
LAYOUT = 'COMPLICATIONS_LAYOUT_STYLES'


def run(*a, **k):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, **k)
    if r.returncode: raise RuntimeError(f'failed: {a[0]}\n{r.stdout[-3000:]}{r.stderr[-3000:]}')
    return r.stdout


def docker(*a, mounts=()):
    vols = [x for src, dst in mounts for x in ('-v', f'{src}:{dst}')]
    return run('docker', 'run', '--rm', '--init', '--network', 'none', '--user', f'{os.getuid()}:{os.getgid()}',
               '-e', 'HOME=/tmp', *vols, IMAGE, *a)


def validate(files):
    """Google's official validator. It exits with 0 even on failure, so read its verdict."""
    def one(f):
        # The schema caps a palette at 5 colours; the watch does not. So validate a truncated copy.
        check = f.with_name('check.xml')
        check.write_text(re.sub(r'colors="(#\w+(?: #\w+)*)"', lambda m: 'colors="' + ' '.join(m[1].split()[:5]) + '"', f.read_text()))
        try: out = docker('sh', '-c', f'java -jar /opt/wff-validator.jar {WFF} /w.xml 2>&1', mounts=[(check, '/w.xml:ro')])
        finally: check.unlink()
        return [] if 'PASSED' in out and 'FAILED' not in out else [l for l in out.splitlines() if 'SEVERE' in l or 'FAILED' in l] or [out[-500:]]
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
        self.h24s = (True, False)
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

    def pills(self, r, n, c):
        """Weave pattern. Google recolours each dash in a native widget, by its distance to a point that follows the
        wrist; here, a radial gradient cut out by the pattern, whose centre also follows the tilt."""
        S, body = self.size, ''
        for g in n.walk():
            if 'g-tubes' in g.classes:
                body += f'<g transform={quoteattr(g.attrs["transform"])}>' + ''.join('<rect fill="#fff" ' + ' '.join(f'{k}={quoteattr(k_.attrs[k])}' for k in ('opacity', 'width', 'height', 'x', 'y', 'rx', 'ry')) + '/>' for k_ in g.kids) + '</g>'
        body = re.sub(r'translate\(([\d.]+), ([\d.]+)\)', r'translate(\1 \2)', body)
        stops = [cols[0] if len(set(cols)) == 1 else '|'.join(cols) for cols in zip(*(self.tubes[v][0] for v in self.variants))]
        for s in stops: self.paint(s)  # first in the palette: the gradient takes the whole palette
        size, m = 2 * S, S // 2
        light = E('RadialGradient', {'centerX': m + S * .3, 'centerY': m + S * .2, 'radius': '@radius', 'colors': '[CONFIGURATION.themeColor]', 'positions': '@stops'})
        # The watch clips each layer to the group, which therefore needs a margin for the movement.
        return [E('Group', {'name': 'g', 'x': -m, 'y': -m, 'width': size, 'height': size},
                  E('PartDraw', {'x': 0, 'y': 0, 'width': size, 'height': size, 'renderMode': 'SOURCE'},
                    E('Gyro', {'x': f'{S / 5:g} / 90 * clamp([ACCELEROMETER_ANGLE_X], -90, 90)', 'y': f'{S / 5:g} / 90 * clamp([ACCELEROMETER_ANGLE_Y], -90, 90)'}),
                    E('Rectangle', {'x': 0, 'y': 0, 'width': size, 'height': size}, E('Fill', {'color': stops[0]}, light))),
                  E('PartImage', {'x': m, 'y': m, 'width': S, 'height': S, 'renderMode': 'MASK'}, E('Image', {'resource': self.svg(body, (0, 0, S, S))})), key=(n.ord, 0))]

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
    def view(self, combo, h24, variant):
        env = {'theme': 1, 'time_format_24_hours': int(h24) if 'time_format_24_hours' in self.css else 1, 'colorway_mapping_id': variant, **dict(combo)}
        key = tuple(sorted(env.items()))
        if key not in self.views:
            v = self.views[key] = View(self.assets, self.face, env)
            if self.tubes:  # colours that the Java code applies afterwards to the hands and halos
                paint = dict(zip(('hour-hand', 'minute-hand', 'hour-hand-aod', 'minute-hand-aod', 'hand-inner', '1', '2'), [c for i, c in enumerate(self.tubes[variant][1]) if i < 7]))
                for n in v.root.walk():
                    name = (n.id or '').replace('hour-hand-inner', 'hand-inner').replace('minute-hand-inner', 'hand-inner').replace('hand-inner-aod', 'hand-inner')
                    name = re.sub(r'^auxiliary-image-(\d)(-aod)?$', r'\1', name) if n.tag == 'image' else name
                    if name in paint: n.attrs['fill'] = n.style['fill'] = paint[name]
        return self.views[key]

    def merged(self, draw, canvas, h24s=None):
        """draw(combo, h24, variant, ambient) -> [elements] or None; returns the tree merged over all settings."""
        def level(axes, combo):
            if axes:
                name = axes[0]
                return join(slug(name), {o[0]: level(axes[1:], combo + ((name, o[1]),)) for o in self.axes[name][2]})
            by = {}
            for h in h24s or self.h24s:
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
        if '|' in v or re.fullmatch('color-[a-f]', c) and c not in self.constant: return f'[CONFIGURATION.themeColor.{self.token.setdefault(v, len(self.token))}]'
        c = self.constant.get(c, c)
        if re.fullmatch(r'#([0-9a-fA-F]{2}){3,4}', c): return argb(c, int(alpha or 255))
        raise ValueError(f'unsupported colour: {v}')

    def palette(self, cols, variant):
        """Colours of an option, in the order the face uses them."""
        out = []
        for token in self.token or {'color-a': 0}:
            names = token.split('|'); c = names[self.variants.index(variant)] if len(names) > 1 else token
            c, _, alpha = c.partition('@')
            c = argb(cols[min(ord(c[-1]) - 97, len(cols) - 1)] if re.fullmatch('color-[a-f]', c) else CONSTANT.get(c, c), int(alpha or 255))
            # The watch updates a colour duplicated in the palette only once: make them differ by one unit.
            while c in out: c = c[:-2] + f'{(int(c[-2:], 16) + (1 if int(c[-2:], 16) < 255 else -1 - len(out))) & 255:02X}'
            out.append(c)
        return ' '.join(out)

    # ---- complications ----------------------------------------------------
    def groups(self):
        """WFF limits a face to 8 slots: spread the layouts over as many faces as needed, merging the slots of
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

    def slot(self, sid, members, found):
        """One WFF slot, for one or more Google complications that are never shown together."""
        def pick(combo, h24=True, v=None, amb=False):
            here = found[combo, h24, v or self.variants[0], amb]
            return next(((i, *here[i]) for i in members if i in here), None)
        seen = [p for (combo, *_), here in found.items() if (p := pick(combo))]
        if not seen: return None
        n, c = seen[0][1:]; kind = n.attrs['#widget']; S = self.size
        rects = [Renderer.place(p[1].style, p[2]) for p in seen]
        orbit = any(p[2].dyn for p in seen)
        if kind == 'ComplicationArc' or orbit: x = y = 0; w = h = S
        else:
            if kind == 'ComplicationLinear': rects += [self.bounds(i) for i in members]
            m = 5 if kind == 'ComplicationBulb' else 0  # ring strokes extend slightly beyond the frame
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
                if not (p := pick(combo, h24, v, amb)): return None
                r = Complication(self, canvas); c = p[2]
                shift = lambda s: (s[0], s[1] - x, s[2] - y, s[3]) if s[0] == 'rot' else s
                from dataclasses import replace
                return r.faces(p[1], replace(c, m=(c.m[0], c.m[1] - x, c.m[2] - y), dyn=tuple(map(shift, c.dyn))), kind, t, self.view(combo, h24, v))
            body = self.finish(self.merged(draw, canvas, (True,)), canvas)
            if body: faces.append(E('Complication', {'type': t}, group(canvas, *body)))
        if kind == 'ComplicationArc':
            # The watch clips the content to this shape, whose width/height is the OUTER edge.
            s = n.style; rx, ry, d, _ = rects[0]; sweep = float(s['Complication.sweep-angle'])
            start = float(s.get('angle', 0)) + (float(s['Complication.center-angle']) - sweep / 2 if 'Complication.center-angle' in s else float(s['Complication.start-angle']))
            outer = min(S, d + 44)
            shape = E('BoundingArc', {'centerX': rx + d / 2, 'centerY': ry + d / 2, 'width': outer, 'height': outer, 'startAngle': start - 4, 'endAngle': start + sweep + 4, 'thickness': (outer - d) / 2 + 26})
        elif orbit:  # it turns with the hand: its shape is the ring it travels along
            turn = next(s for s in seen[0][2].dyn if s[0] == 'rot'); rx, ry, rw, rh = rects[0]
            r, half = math.hypot(rx + rw / 2 - turn[1], ry + rh / 2 - turn[2]), max(rw, rh) / 2 + 4
            shape = E('BoundingArc', {'centerX': turn[1], 'centerY': turn[2], 'width': 2 * (r + half), 'height': 2 * (r + half), 'startAngle': 0, 'endAngle': 359.5, 'isRoundEdge': 'TRUE', 'thickness': 2 * half})
        else: shape = E('BoundingBox', {'x': 0, 'y': 0, 'width': w, 'height': h})
        return E('ComplicationSlot', {'slotId': sid, 'x': x, 'y': y, 'width': w, 'height': h, 'supportedTypes': ' '.join(types + ['EMPTY']),
                                      'displayName': self.string(self.apk.deref(a['name'])[0]),
                                      'isCustomizable': 'FALSE' if a.get('fixedComplicationDataSource') == 'true' else 'TRUE'},
                 E('DefaultProviderPolicy', policy), shape, *faces, E('Complication', {'type': 'EMPTY'}), key=(n.ord, 0))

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
        found = {}

        def draw(combo, h24, v, amb):
            r = Renderer(self, (S, S)); es = r.node(self.view(combo, h24, v).root, Ctx(0, 0, S, S, amb))
            found[combo, h24, v, amb] = r.found
            return es
        self.token = {}
        scene = self.merged(draw, (S, S))
        scene = self.finish(scene, (S, S), sorted({n.ord for here in found.values() for n, _ in here.values()}))
        order = {id(e): (e.key or (0, 0)) for e in scene}
        made = {sid: self.slot(sid, m, found) for sid, m in slots.items()}
        made = {k: v for k, v in made.items() if v}
        # Slots go directly into the scene; each one comes after the elements that precede it in the view.
        for e in sorted(made.values(), key=lambda e: e.key):
            at = next((i for i, x in enumerate(scene) if x.tag != 'ComplicationSlot' and self.first(x, order) > e.key), len(scene))
            scene.insert(at, e)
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
        for e in scene:
            for k in e.walk():
                if k.attrs.get('positions') == '@stops':
                    # The watch ignores "positions" and spaces colours evenly: the 3rd one must fall off screen.
                    n = len(self.token) - 1; k.attrs |= {'positions': ' '.join(f'{i / n:.4g}' for i in range(n + 1)), 'radius': S * .55 * n}
                k._xml = None
            e._xml = None
        out = E('WatchFace', {'width': S, 'height': S, 'clipShape': 'CIRCLE'},
                E('Metadata', {'key': 'CLOCK_TYPE', 'value': 'ANALOG' if any(k in ' '.join(map(str, scene)) for k in ('AnalogClock', 'HOUR_0_11_MINUTE')) else 'DIGITAL'}),
                E('Metadata', {'key': 'PREVIEW_TIME', 'value': '10:09:36'}), E('UserConfigurations', None, *conf) if conf else '',
                E('Scene', {'backgroundColor': '#FF000000'}, *scene))
        if full: self.axes[LAYOUT] = full
        return '<?xml version="1.0" encoding="utf-8"?>\n' + str(out)

    @staticmethod
    def first(e, order): return order.get(id(e), (0, 0))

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
        used = set(re.findall(r'resource="(\w+)"', xml))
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
        """Name of each face; if there are several, followed by the word its layouts share ("Analog", "Digital")."""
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
