#!/bin/bash
# Build Softfall.app next to this script, in build/.
# Set RELEASE=1 to require the pinned computer-use-mac commit and refuse sibling/override checkouts.
set -euo pipefail
cd "$(dirname "$0")"
app=build/Softfall.app
PINNED_COMPUTER_USE_MAC=1e45c3817b8273ea2c6e3ca558b7ef8ac8aa8690
if [ "${RELEASE:-0}" = "1" ] && [ -n "${COMPUTER_USE_MAC:-}" ]; then
  echo "RELEASE=1 refuses COMPUTER_USE_MAC overrides; unset COMPUTER_USE_MAC to build the pinned commit $PINNED_COMPUTER_USE_MAC." >&2
  exit 1
fi
rm -rf build
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources/brain" build/Softfall.iconset
[ -f Sources/Speech.swift ] || { echo "Missing Swift source: Sources/Speech.swift" >&2; exit 1; }
swiftc -O -swift-version 5 -target arm64-apple-macos14.0 Sources/*.swift -o "$app/Contents/MacOS/Softfall"
cp Info.plist "$app/Contents/"
version=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' ../softfall/settings.py)
build_num=$(git rev-list --count HEAD 2>/dev/null || echo 1)
[[ "$build_num" =~ ^[0-9]+$ ]] && [ "$build_num" -ge 1 ] || build_num=1
plutil -replace CFBundleShortVersionString -string "$version" "$app/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$build_num" "$app/Contents/Info.plist"
plutil -replace SoftfallBuild -string "$(git log -1 --format='%h of %cd' --date=format:'%d %b %Y %H:%M' 2> /dev/null || echo 'built without git')" "$app/Contents/Info.plist"
swiftc icon.swift -o build/icon && build/icon build/Softfall.iconset && iconutil -c icns build/Softfall.iconset -o "$app/Contents/Resources/Softfall.icns"
(cd ../softfall && cp brain.py bridge.py computer.py decide.py doctor.py ears.py gate.json gate.py gsr.py hands.py intent.py lexicon.py mac.py mcp.py models.py people.py planner.py settings.py sound.py speech.py turn.py undo.py "../mac/$app/Contents/Resources/brain/")
# computer-use-mac sees and uses the desktop. It sits inside the app and works under the app's permissions.
helper=""
if [ "${RELEASE:-0}" = "1" ]; then
  if [ -n "${COMPUTER_USE_MAC:-}" ]; then
    echo "RELEASE=1 refuses COMPUTER_USE_MAC overrides; unset COMPUTER_USE_MAC to build the pinned commit $PINNED_COMPUTER_USE_MAC." >&2
    exit 1
  fi
  helper=$PWD/build/computer-use-mac
  git clone -q https://github.com/agent-sh/computer-use-mac "$helper"
  git -C "$helper" checkout -q "$PINNED_COMPUTER_USE_MAC"
  actual=$(git -C "$helper" rev-parse HEAD)
  if [ "$actual" != "$PINNED_COMPUTER_USE_MAC" ]; then
    echo "Expected computer-use-mac $PINNED_COMPUTER_USE_MAC, got $actual." >&2
    exit 1
  fi
else
  helper=${COMPUTER_USE_MAC:-}
  for at in ../../../agent-sh/computer-use-mac ../../computer-use-mac; do [ -n "$helper" ] || [ ! -x "$at/build.sh" ] || helper=$at; done
  if [ -z "$helper" ]; then
    helper=$PWD/build/computer-use-mac
    git clone -q https://github.com/agent-sh/computer-use-mac "$helper"
    git -C "$helper" checkout -q "$PINNED_COMPUTER_USE_MAC"
  fi
fi
if [ -d "$helper/Sources" ]; then
  mkdir -p "$helper/build"
  swiftc -O -swift-version 5 -target arm64-apple-macos14.0 "$helper"/Sources/*.swift -o "$helper/build/computer-use-mac"
else
  "$helper/build.sh"
fi
grep -q visible_only= "$helper/build/computer-use-mac" || { echo "computer-use-mac in $helper is older than Softfall needs. Update it."; exit 1; }
cp "$helper/build/computer-use-mac" "$app/Contents/MacOS/"
# A steady signature keeps the permissions across builds. Without a certificate they are asked for again each time.
name=$(security find-identity -v -p codesigning | sed -n 's/.*"\(Apple Development: .*\)"/\1/p' | head -1)
sign() { codesign --force --options runtime --sign "$1" "$app/Contents/MacOS/computer-use-mac" 2>/dev/null && codesign --force --options runtime --entitlements entitlements.plist --sign "$1" "$app" 2>/dev/null; }
sign "${name:--}" || { sign - && echo "The certificate could not be used (is this an SSH session?), so this build has a temporary signature."; }
codesign --verify --strict "$app" && echo "Built mac/$app"
