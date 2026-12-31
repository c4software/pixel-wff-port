# pixel-wff-port

Converts the faces of the **Google Pixel Watch Faces** app into *Watch Face Format* (WFF v5) faces that can be installed one by one on a Wear OS watch.

Google keeps some faces for some watch models. Its app describes them in an internal format ("Pele": `.view`, `.css` and `.defs` files); this script reads it and rewrites it in the public Wear OS format. Nothing is drawn by hand: shapes, colours, fonts, strings and layouts all come from the APK you provide.

**Neither the Google APK nor any resource extracted from it is in this repository.** Download the version used here yourself: [Google Pixel Watch Faces 5.0.231 (`.apk` file) on APKMirror](https://www.apkmirror.com/apk/google-inc/google-watch-faces-wear-os/google-pixel-watch-faces-wear-os-5-0-231-924930285-release/).

## The faces

Screenshots taken on a Pixel Watch 3 (41 mm) set to French: active screen on the left, ambient mode on the right.

<table>
<tr><td align="center"><img src="screenshots/scanalog.png" width="130" alt="Stephen Curry"> <img src="screenshots/scanalog-ambient.png" width="130" alt="Stephen Curry, ambient mode"><br><b>Stephen Curry</b><br><code>scanalog</code></td><td align="center"><img src="screenshots/modular_default.png" width="130" alt="Modular"> <img src="screenshots/modular_default-ambient.png" width="130" alt="Modular, ambient mode"><br><b>Modular</b><br><code>modular_default</code></td><td align="center"><img src="screenshots/modular_linear.png" width="130" alt="Modular, linear"> <img src="screenshots/modular_linear-ambient.png" width="130" alt="Modular, linear, ambient mode"><br><b>Modular, linear</b><br><code>modular_linear</code></td></tr>
<tr><td align="center"><img src="screenshots/reveal.png" width="130" alt="Reveal"> <img src="screenshots/reveal-ambient.png" width="130" alt="Reveal, ambient mode"><br><b>Reveal</b><br><code>reveal</code></td><td align="center"><img src="screenshots/boldutility20.png" width="130" alt="Bold"> <img src="screenshots/boldutility20-ambient.png" width="130" alt="Bold, ambient mode"><br><b>Bold</b><br><code>boldutility20</code></td><td align="center"><img src="screenshots/bedtimemode.png" width="130" alt="Bedtime"> <img src="screenshots/bedtimemode-ambient.png" width="130" alt="Bedtime, ambient mode"><br><b>Bedtime</b><br><code>bedtimemode</code></td></tr>
<tr><td align="center"><img src="screenshots/rushhour.png" width="130" alt="Corsa"> <img src="screenshots/rushhour-ambient.png" width="130" alt="Corsa, ambient mode"><br><b>Corsa</b><br><code>rushhour</code></td><td align="center"><img src="screenshots/expedition_analog.png" width="130" alt="Expedition, analog"> <img src="screenshots/expedition_analog-ambient.png" width="130" alt="Expedition, analog, ambient mode"><br><b>Expedition, analog</b><br><code>expedition_analog</code></td><td align="center"><img src="screenshots/expedition_digital.png" width="130" alt="Expedition, digital"> <img src="screenshots/expedition_digital-ambient.png" width="130" alt="Expedition, digital, ambient mode"><br><b>Expedition, digital</b><br><code>expedition_digital</code></td></tr>
<tr><td align="center"><img src="screenshots/concentric20.png" width="130" alt="Concentric"> <img src="screenshots/concentric20-ambient.png" width="130" alt="Concentric, ambient mode"><br><b>Concentric</b><br><code>concentric20</code></td><td align="center"><img src="screenshots/chronograph.png" width="130" alt="Chronograph"> <img src="screenshots/chronograph-ambient.png" width="130" alt="Chronograph, ambient mode"><br><b>Chronograph</b><br><code>chronograph</code></td><td align="center"><img src="screenshots/tubes.png" width="130" alt="Weave"> <img src="screenshots/tubes-ambient.png" width="130" alt="Weave, ambient mode"><br><b>Weave</b><br><code>tubes</code></td></tr>
<tr><td align="center"><img src="screenshots/artsandculture.png" width="130" alt="Arts &amp; Culture"> <img src="screenshots/artsandculture-ambient.png" width="130" alt="Arts &amp; Culture, ambient mode"><br><b>Arts &amp; Culture</b><br><code>artsandculture</code></td></tr>
</table>

## Requirements

- Python 3.9 or later, no extra module;
- Java 17 or later, for the SDK tools;
- the Android SDK (`build-tools`, `platform-tools` and one platform, API 31 or later), in `~/Android/Sdk` or `$ANDROID_HOME`;
- `rsvg-convert` (`librsvg` package);
- Docker, for the decompiler (jadx) and Google's official validator, both run without network access;
- the Android debug key `~/.android/debug.keystore`, created by Android Studio or with:

```sh
mkdir -p ~/.android
keytool -genkeypair -keystore ~/.android/debug.keystore -storepass android -keypass android \
  -alias androiddebugkey -keyalg RSA -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
```

The watch must support WFF v5: the faces are built with a minimum SDK of 36.

## Usage

```sh
docker build -t pixel-wff-tools .          # once

./port.py google.apk all                   # every face
./port.py google.apk scanalog modular      # or only these

adb connect IP:PORT                        # wireless debugging on the watch
adb install -r build/scanalog/scanalog.apk
```

`modular` and `expedition` each produce two faces, so the names passed to `port.py` differ slightly from the output names shown above.

The face then appears in the watch's list of faces. Colours, layout and complications are set from the watch as usual.

`./shot.sh IP:PORT scanalog …` installs faces, activates them and saves their screenshots to `screenshots/`. It changes the active face of the watch.

The resulting APKs contain Google resources: they are for personal use, do not publish them.

## Limitations

- **Modular** and **Expedition** are split into two faces, because the format allows only 8 complication slots.
- **Chronograph** has no stopwatch: apart from the seconds, its small dials stay at zero.
- **Weave**: the pattern's colour is approximated with a gradient, and the dashes do not change size.
- **Arts & Culture** shows a single fixed artwork.
- **Reveal** always stays revealed.
- **Corsa**: two complications turn with the hand and their touch areas overlap, so a tap may open the wrong one.
- Titles are shown in round complications only, not in arc or linear ones.
- **Concentric**, half-dial layout: a few numbers are cut off at the left edge. Whether the original does the same is unknown.
- Checked on a single watch, in French, with the 24-hour format, then on a Wear OS 7 emulator, in English, with the 12-hour format. Every layout was looked at on the watch, but only a few colour palettes; the on/off options and the on-watch editor were not tested. The latest corrections were only seen on the emulator.

## The code

| File | Role |
|---|---|
| `port.py` | command line, settings, slots, build and validation |
| `pele.py` | reads `.view`, `.css` and `.defs`, style cascade |
| `apk.py` | APK resources and colour palettes |
| `tree.py` | face tree, merging of variants (palette, ambient, 12/24 h, layout) |
| `render.py` | shapes, text, hands, masks |
| `complications.py` | round, arc and linear complications |
| `fonts.py`, `png.py` | frozen fonts, image masks |

## License

The code is under the [MIT](LICENSE) license. It does not cover the faces, their names or their artwork, including in the screenshots: those belong to their respective owners. Personal project, not affiliated with Google.
