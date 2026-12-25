#!/bin/bash
# Build Softfall.app next to this script, in build/.
set -euo pipefail
cd "$(dirname "$0")"
app=build/Softfall.app
rm -rf build
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources/brain" build/Softfall.iconset
swiftc -O -swift-version 5 -target arm64-apple-macos15.0 Sources/*.swift -o "$app/Contents/MacOS/Softfall"
cp Info.plist "$app/Contents/"
plutil -replace CFBundleShortVersionString -string "$(sed -n 's/^VERSION = "\(.*\)"/\1/p' ../softfall/settings.py)" "$app/Contents/Info.plist"
plutil -replace SoftfallBuild -string "$(git log -1 --format='%h of %cd' --date=format:'%d %b %Y %H:%M' 2> /dev/null || echo 'built without git')" "$app/Contents/Info.plist"
swiftc icon.swift -o build/icon && build/icon build/Softfall.iconset && iconutil -c icns build/Softfall.iconset -o "$app/Contents/Resources/Softfall.icns"
(cd ../softfall && cp doctor.py brain.py bridge.py ears.py gate.json computer.py decide.py gate.py hands.py intent.py mac.py mcp.py models.py people.py planner.py settings.py sound.py speech.py turn.py "../mac/$app/Contents/Resources/brain/")
# computer-use-mac sees and uses the desktop. It sits inside the app and works under the app's permissions.
helper=${COMPUTER_USE_MAC:-}
for at in ../../../agent-sh/computer-use-mac ../../computer-use-mac; do [ -n "$helper" ] || [ ! -x "$at/build.sh" ] || helper=$at; done
if [ -z "$helper" ]; then
  helper=$PWD/build/computer-use-mac
  git clone -q https://github.com/agent-sh/computer-use-mac "$helper"
  git -C "$helper" checkout -q 53a5d0696c0decba5a5aabb92a75edb3b9c4b354
fi
"$helper/build.sh"
grep -q visible_only= "$helper/build/computer-use-mac" || { echo "computer-use-mac in $helper is older than Softfall needs. Update it."; exit 1; }
cp "$helper/build/computer-use-mac" "$app/Contents/MacOS/"
# A steady signature keeps the permissions across builds. Without a certificate they are asked for again each time.
name=$(security find-identity -v -p codesigning | sed -n 's/.*"\(Apple Development: .*\)"/\1/p' | head -1)
sign() { codesign --force --options runtime --sign "$1" "$app/Contents/MacOS/computer-use-mac" 2>/dev/null && codesign --force --options runtime --entitlements entitlements.plist --sign "$1" "$app" 2>/dev/null; }
sign "${name:--}" || { sign - && echo "The certificate could not be used (is this an SSH session?), so this build has a temporary signature."; }
codesign --verify --strict "$app" && echo "Built mac/$app"
