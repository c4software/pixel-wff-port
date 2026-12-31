#!/bin/bash
# shot.sh IP:PORT FACE…: installs each face from build/, activates it, and saves the active and ambient screens to screenshots/.
# This changes the active face of the watch: put yours back afterwards. Set PACKAGE if port.py was run with --package.
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: $0 IP:PORT FACE…" >&2; exit 2; }
cd "$(dirname "$0")"; mkdir -p screenshots
export PATH="$PATH:${ANDROID_HOME:-$HOME/Android/Sdk}/platform-tools"
D=(timeout 40 adb -s "$1"); shift
shot() {  # an interrupted capture must not replace a good one
  "${D[@]}" exec-out screencap -p > "$part"
  [ "$(tail -c 8 "$part" | head -c 4)" = IEND ] || { echo "incomplete screenshot: $1" >&2; exit 1; }
  cp "$part" "screenshots/$1.png"
}
part=$(mktemp screenshots/.partial-XXXXXX); trap 'rm -f "$part"' EXIT
for f in "$@"; do
  [ -f "build/$f/$f.apk" ] || { echo "not built: $f" >&2; exit 1; }
  "${D[@]}" install -r "build/$f/$f.apk" >/dev/null
  reply=$("${D[@]}" shell "input keyevent KEYCODE_WAKEUP; am broadcast -a com.google.android.wearable.app.DEBUG_SURFACE --es operation set-watchface --es watchFaceId ${PACKAGE:-local.pixelwff}.$f")
  [[ $reply == *"result=1"* ]] || { echo "could not activate $f: $reply" >&2; exit 1; }
  sleep 4; "${D[@]}" shell input keyevent KEYCODE_WAKEUP; sleep 1; shot "$f"
  "${D[@]}" shell input keyevent KEYCODE_SLEEP; sleep 4; shot "$f-ambient"
  "${D[@]}" shell input keyevent KEYCODE_WAKEUP; echo "$f"
done
