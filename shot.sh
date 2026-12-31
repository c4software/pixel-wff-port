#!/bin/bash
# shot.sh IP:PORT CADRAN… : installe chaque cadran de build/, l'active, et range l'écran actif et la veille dans captures/.
# Le cadran actif de la montre change : remettre le sien ensuite.
cd "$(dirname "$0")" && mkdir -p captures || exit 1
export PATH="$PATH:$HOME/Android/Sdk/platform-tools"; D="timeout 40 adb -s $1"; shift
for f in "$@"; do
  $D install -r "build/$f/$f.apk" >/dev/null || exit 1
  $D shell "input keyevent KEYCODE_WAKEUP; am broadcast -a com.google.android.wearable.app.DEBUG_SURFACE --es operation set-watchface --es watchFaceId local.pixelwff.$f" >/dev/null
  sleep 4; $D shell input keyevent KEYCODE_WAKEUP; sleep 1; $D exec-out screencap -p > "captures/$f.png"
  $D shell input keyevent KEYCODE_SLEEP; sleep 4; $D exec-out screencap -p > "captures/$f-veille.png"
  $D shell input keyevent KEYCODE_WAKEUP; echo "$f"
done
