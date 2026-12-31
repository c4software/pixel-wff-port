# pixel-wff-port

Convertit les cadrans de l'application **Google Pixel Watch Faces** en cadrans *Watch Face Format* (WFF v5), installables un par un sur une montre Wear OS.

Google réserve certains cadrans à certains modèles. Son application les décrit dans un format interne (« Pele » : des fichiers `.view`, `.css` et `.defs`) ; ce script le lit et le réécrit dans le format public de Wear OS. Il n'y a rien de dessiné à la main : formes, couleurs, polices, textes et dispositions viennent de l'APK que vous fournissez.

**Ni l'APK de Google ni aucune de ses ressources ne sont dans ce dépôt.** Version utilisée, à télécharger soi-même : [Google Pixel Watch Faces 5.0.231 sur APKMirror](https://www.apkmirror.com/apk/google-inc/google-watch-faces-wear-os/google-pixel-watch-faces-wear-os-5-0-231-924930285-release/).

## Les cadrans

Captures prises sur une Pixel Watch 3 (41 mm) : écran actif à gauche, veille à droite.

<table>
<tr><td align="center"><img src="captures/scanalog.png" width="130" alt="Stephen Curry"> <img src="captures/scanalog-veille.png" width="130" alt="Stephen Curry, en veille"><br><b>Stephen Curry</b><br><code>scanalog</code></td><td align="center"><img src="captures/modular_default.png" width="130" alt="Modular"> <img src="captures/modular_default-veille.png" width="130" alt="Modular, en veille"><br><b>Modular</b><br><code>modular_default</code></td><td align="center"><img src="captures/modular_linear.png" width="130" alt="Modular, lignes"> <img src="captures/modular_linear-veille.png" width="130" alt="Modular, lignes, en veille"><br><b>Modular, lignes</b><br><code>modular_linear</code></td></tr>
<tr><td align="center"><img src="captures/reveal.png" width="130" alt="Reveal"> <img src="captures/reveal-veille.png" width="130" alt="Reveal, en veille"><br><b>Reveal</b><br><code>reveal</code></td><td align="center"><img src="captures/boldutility20.png" width="130" alt="Bold"> <img src="captures/boldutility20-veille.png" width="130" alt="Bold, en veille"><br><b>Bold</b><br><code>boldutility20</code></td><td align="center"><img src="captures/bedtimemode.png" width="130" alt="Bedtime"> <img src="captures/bedtimemode-veille.png" width="130" alt="Bedtime, en veille"><br><b>Bedtime</b><br><code>bedtimemode</code></td></tr>
<tr><td align="center"><img src="captures/rushhour.png" width="130" alt="Corsa"> <img src="captures/rushhour-veille.png" width="130" alt="Corsa, en veille"><br><b>Corsa</b><br><code>rushhour</code></td><td align="center"><img src="captures/expedition_analog.png" width="130" alt="Expedition, aiguilles"> <img src="captures/expedition_analog-veille.png" width="130" alt="Expedition, aiguilles, en veille"><br><b>Expedition, aiguilles</b><br><code>expedition_analog</code></td><td align="center"><img src="captures/expedition_digital.png" width="130" alt="Expedition, numérique"> <img src="captures/expedition_digital-veille.png" width="130" alt="Expedition, numérique, en veille"><br><b>Expedition, numérique</b><br><code>expedition_digital</code></td></tr>
<tr><td align="center"><img src="captures/concentric20.png" width="130" alt="Concentric"> <img src="captures/concentric20-veille.png" width="130" alt="Concentric, en veille"><br><b>Concentric</b><br><code>concentric20</code></td><td align="center"><img src="captures/chronograph.png" width="130" alt="Chronograph"> <img src="captures/chronograph-veille.png" width="130" alt="Chronograph, en veille"><br><b>Chronograph</b><br><code>chronograph</code></td><td align="center"><img src="captures/tubes.png" width="130" alt="Weave"> <img src="captures/tubes-veille.png" width="130" alt="Weave, en veille"><br><b>Weave</b><br><code>tubes</code></td></tr>
<tr><td align="center"><img src="captures/artsandculture.png" width="130" alt="Arts &amp; Culture"> <img src="captures/artsandculture-veille.png" width="130" alt="Arts &amp; Culture, en veille"><br><b>Arts &amp; Culture</b><br><code>artsandculture</code></td></tr>
</table>

## Prérequis

- Python 3, sans module supplémentaire ;
- le SDK Android (`build-tools` et une plateforme), dans `~/Android/Sdk` ou `$ANDROID_HOME` ;
- `rsvg-convert` (paquet `librsvg`) ;
- Docker, pour la décompilation (jadx) et le validateur officiel de Google, lancés sans accès au réseau ;
- la clé de débogage Android `~/.android/debug.keystore`, créée par Android Studio ou ainsi :

```sh
keytool -genkeypair -keystore ~/.android/debug.keystore -storepass android -keypass android \
  -alias androiddebugkey -keyalg RSA -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
```

La montre doit accepter le WFF v5 : les cadrans sont construits pour le SDK 36 au minimum.

## Utilisation

```sh
docker build -t pixel-wff-tools .          # une seule fois

./port.py google.apk all                   # tous les cadrans
./port.py google.apk scanalog modular      # ou seulement ceux-ci

adb connect IP:PORT                        # débogage sans fil de la montre
adb install -r build/scanalog/scanalog.apk
```

Le cadran apparaît ensuite dans la liste des cadrans de la montre. Couleurs, disposition et complications se règlent comme d'habitude.

`./shot.sh IP:PORT scanalog …` installe des cadrans, les active et range leurs captures dans `captures/`. Il change le cadran actif de la montre.

Les APK produits contiennent des ressources de Google : ils sont pour un usage personnel, ne les publiez pas.

## Limites

- **Modular** et **Expedition** sont coupés en deux cadrans : le format n'autorise que 8 emplacements de complications.
- **Chronograph** n'a pas de chronomètre : ses petits cadrans restent à zéro, sauf les secondes.
- **Weave** : la couleur du motif est approchée par un dégradé, et les traits ne changent pas de taille.
- **Arts & Culture** affiche une œuvre fixe.
- **Reveal** reste toujours dévoilé.
- **Corsa** : deux complications tournent avec l'aiguille et leurs zones tactiles se recouvrent ; un appui peut ouvrir l'une pour l'autre.
- Vérifié sur une seule montre, en français et au format 24 h. Toutes les dispositions ont été regardées, mais seulement quelques palettes de couleurs ; le format 12 h et les options à cocher ne l'ont pas été.

## Le code

| Fichier | Rôle |
|---|---|
| `port.py` | commande, réglages, emplacements, construction et validation |
| `pele.py` | lecture des `.view`, `.css` et `.defs`, cascade de styles |
| `apk.py` | ressources de l'APK et palettes de couleurs |
| `tree.py` | arbre du cadran, fusion des variantes (palette, veille, 12/24 h, disposition) |
| `render.py` | formes, textes, aiguilles, masques |
| `complications.py` | complications rondes, en arc et en ligne |
| `fonts.py`, `png.py` | polices figées, masques d'images |

## Licence

Le code est sous licence [MIT](LICENSE). Elle ne couvre pas les cadrans, leurs noms ni leurs visuels, y compris dans les captures : ils appartiennent à leurs propriétaires. Projet personnel, sans lien avec Google.
