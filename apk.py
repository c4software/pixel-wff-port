"""Extraction de l'APK Google : ressources, emplacements, palettes."""
import re, subprocess, zipfile
from pathlib import Path


class Apk:
    def __init__(self, path, aapt2):
        self.path, self.aapt2, self.zip = str(path), str(aapt2), zipfile.ZipFile(path)
        self.res, self.by_name = {}, {}
        cur = None
        for line in self._aapt('dump', 'resources').splitlines():
            if m := re.match(r'\s+resource (0x[0-9a-f]+) (\S+)', line):
                cur = self.res[m[1]] = {'name': m[2], 'values': {}}
                self.by_name[m[2]] = cur
            elif cur and (m := re.match(r'\s+\(([^)]*)\) (.*)', line)):
                cur['values'][m[1]] = m[2].strip()

    def _aapt(self, *a):
        return subprocess.run([self.aapt2, *a, self.path], check=True, capture_output=True, text=True).stdout

    def file(self, name):
        for v in self.by_name[name]['values'].values():
            if m := re.match(r'\(file\) (\S+)', v):
                return m[1]
        raise KeyError(name)

    def strings(self, name):
        return {loc: v[1:-1] for loc, v in self.by_name[name]['values'].items() if v.startswith('"')}

    def deref(self, value):
        """@0x7f… -> (nom de ressource, valeur par défaut)."""
        if value.startswith('@') and (r := self.res.get(value[1:])):
            v = r['values'].get('', next(iter(r['values'].values()), ''))
            return r['name'].split('/', 1)[1], v.strip('"')
        return None, value

    def xml(self, name):
        """Arbre [(tag, attrs, enfants)] d'un XML compilé."""
        path = name if name == 'AndroidManifest.xml' else self.file(name)
        out = subprocess.run([self.aapt2, 'dump', 'xmltree', '--file', path, self.path],
                             check=True, capture_output=True, text=True).stdout
        root = ('#root', {}, []); stack = [(-1, root)]
        for line in out.splitlines():
            if m := re.match(r'(\s*)E: (\S+)', line):
                ind = len(m[1])
                while stack[-1][0] >= ind:
                    stack.pop()
                node = (m[2], {}, [])
                stack[-1][1][2].append(node); stack.append((ind, node))
            elif m := re.match(r'\s*A: (?:\S*:)?(\w+)(?:\(0x[0-9a-f]+\))?=(.*)', line):
                stack[-1][1][1][m[1]] = re.sub(r' \(Raw:.*', '', m[2]).strip('"')
        return root


    def label(self, schema):
        """Nom du cadran : libellé du service dont les métadonnées pointent sur ce schéma."""
        for svc in find(self.xml('AndroidManifest.xml'), 'service'):
            for md in find(svc, 'meta-data'):
                ref = md[1].get('resource', '')
                if ref[1:] in self.res and self.res[ref[1:]]['name'] == schema:
                    return self.deref(svc[1]['label'])[0]
        # Modular et Weave construisent leur schéma dans le code : pas de métadonnée, on se fie au nom.
        name = schema.replace('xml/watch_face_', '') + '_watch_face_name'
        if 'string/' + name in self.by_name: return name
        raise KeyError(schema)


def find(node, tag):
    for k in node[2]:
        if k[0] == tag:
            yield k
        yield from find(k, tag)


HEX = r'Color\.parseColor\("(#[0-9A-Fa-f]{6,8})"\)'


def palettes(sources):
    """[(fichier, identifiant, couleurs, variante de style)] : elles ne sont que dans le code. On repère la
    forme des appels, pas le nom (obscurci) des classes, pour survivre à un changement de version."""
    out = []
    for f in Path(sources).rglob('*.java'):
        text = f.read_text(errors='replace')
        if 'parseColor' not in text or 'R.string.' not in text:
            continue
        names = dict(re.findall(r'int (\w+) = ' + HEX, text))
        variants = dict(re.findall(r'new \w+\((\w+), "(\w+)"\)', text))
        arg = rf'(?:Integer\.valueOf\()?(?:{HEX.replace("(#", "(?:#")}|\w+)\)?'
        for m in re.finditer(rf'(?:(\w+) = )?new \w+\(R\.string\.(\w+)((?:, {arg})+)(?:, \w+\.\w+\(\d+\))?\)(?:, "(\w+)"\))?', text):
            cols = [h or names.get(v) for h, v in re.findall(rf', (?:Integer\.valueOf\()?(?:{HEX}|(\w+))', m[3])]
            six = len(cols) >= 8 and all(cols[:6])
            cols = cols[:6 if six else 4]
            if len(cols) >= 4 and cols[0] and cols[1]:
                out.append((f, m[2], [c or cols[0] for c in cols], m[4] or variants.get(m[1]) or 'Default'))
    return out


def choose(defs, face, wanted):
    """Un même identifiant a plusieurs définitions : celles du cadran d'abord, puis la variante attendue."""
    best = {}
    for f, key, cols, variant in defs:
        score = (f.parent.name == face, variant in wanted, variant == 'Default')
        if key not in best or score > best[key][0]: best[key] = (score, cols, variant)
    return {k: v[1:] for k, v in best.items()}


def tube_colors(sources, face):
    """Weave : {variante: ([3 couleurs du dégradé], [couleurs des aiguilles et des halos])}, écrites dans son service."""
    out = {'Default': (['color-a', 'color-c', 'color-d'], ['color-a'] * 4 + ['black', 'color-a', 'color-d', 'color-a'])}
    for f in Path(sources).glob(f'**/{face}/*.java'):
        for m in re.finditer(rf'new \w+\("(\w+)"((?:, {HEX}){{3}})((?:, "[\w#-]+"){{8}})\)', f.read_text(errors='replace')):
            out[m[1]] = re.findall('"(#\\w+)"', m[2]), re.findall('"([^"]+)"', m[m.lastindex])
    return out


def fixed_colors(sources, face):
    """Arts & Culture n'a pas de palette : couleurs de repli de son service, quand aucune œuvre n'est chargée."""
    for f in Path(sources).glob(f'**/{face}/*.java'):
        text = f.read_text(errors='replace')
        if m := re.search(rf'\w+\({HEX}, {HEX}\)', text):
            return [m[1], m[2], *re.findall(rf'"color-c", {HEX}', text)[:1]]
