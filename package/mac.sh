#!/bin/bash
# Build the Mac app for a release, signed with a Developer ID and notarized by Apple:
# dist/Softfall-mac-arm64.zip and dist/Softfall-mac-arm64.dmg with SHA-256 checksums.
# Always enforces RELEASE=1 so computer-use-mac is strictly built from its pinned commit.
#
# Interactive Xcode mode (Mac with Xcode signed in to your Apple team + notarytool keychain profile):
#   TEAM=ABCDE12345 NOTARY_PROFILE=softfall-notary package/mac.sh          build, sign, notarize ZIP+DMG
#   TEAM=ABCDE12345 NOTARY_PROFILE=softfall-notary package/mac.sh finish   the rest, when Apple took longer than this waits
#
# Headless CI mode (Developer ID certificate in keychain + notarytool credentials):
#   SIGN_IDENTITY="Developer ID Application: ..." NOTARY_KEY=... NOTARY_KEY_ID=... NOTARY_ISSUER=... package/mac.sh
#   (or NOTARY_PROFILE=... instead of NOTARY_KEY/KEY_ID/ISSUER)
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -n "${COMPUTER_USE_MAC:-}" ]; then
  echo "RELEASE=1 refuses COMPUTER_USE_MAC overrides; unset COMPUTER_USE_MAC to build the pinned commit." >&2
  exit 1
fi
export RELEASE=1

notarize_item() {
  local target=$1
  if [ -n "${NOTARY_KEY:-}" ]; then
    : "${NOTARY_KEY_ID:?Set NOTARY_KEY_ID when using NOTARY_KEY}"
    : "${NOTARY_ISSUER:?Set NOTARY_ISSUER when using NOTARY_KEY}"
    xcrun notarytool submit "$target" --key "$NOTARY_KEY" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER" --wait
  elif [ -n "${NOTARY_PROFILE:-}" ]; then
    xcrun notarytool submit "$target" --keychain-profile "$NOTARY_PROFILE" --wait
  elif [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_PASSWORD:-}" ] && [ -n "${TEAM:-}" ]; then
    xcrun notarytool submit "$target" --apple-id "$APPLE_ID" --password "$APPLE_PASSWORD" --team-id "$TEAM" --wait
  else
    return 1
  fi
}

work=dist/mac archive=dist/mac/Softfall.xcarchive
if [ -n "${SIGN_IDENTITY:-}" ]; then
  RELEASE=1 mac/build.sh
  rm -rf "$work"
  mkdir -p "$work/done"
  cp -R mac/build/Softfall.app "$work/done/"
  codesign --force --options runtime --timestamp --sign "$SIGN_IDENTITY" "$work/done/Softfall.app/Contents/MacOS/computer-use-mac"
  codesign --force --options runtime --timestamp --entitlements mac/entitlements.plist --sign "$SIGN_IDENTITY" "$work/done/Softfall.app"
  codesign --verify --deep --strict "$work/done/Softfall.app"
  ditto -c -k --keepParent "$work/done/Softfall.app" "$work/notarize.zip"
  notarize_item "$work/notarize.zip" || { echo "Set NOTARY_KEY/NOTARY_KEY_ID/NOTARY_ISSUER or NOTARY_PROFILE for notarization." >&2; exit 1; }
  xcrun stapler staple -q "$work/done/Softfall.app"
else
  : "${TEAM:?Name your Apple team in TEAM (or set SIGN_IDENTITY for headless signing)}"
  export TEAM
  if [ "${1:-}" != finish ]; then
    RELEASE=1 mac/build.sh
    rm -rf "$work"
    mkdir -p "$archive/Products/Applications"
    cp -R mac/build/Softfall.app "$archive/Products/Applications/"
    python3 - <<'E'
import datetime, os, plistlib
from pathlib import Path
work, team = Path("dist/mac"), os.environ["TEAM"]
app = plistlib.loads((work / "Softfall.xcarchive/Products/Applications/Softfall.app/Contents/Info.plist").read_bytes())
facts = {"ApplicationPath": "Applications/Softfall.app", "Architectures": ["arm64"], "SigningIdentity": "Apple Development", "Team": team}
facts |= {k: app[k] for k in ("CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion")}
(work / "Softfall.xcarchive/Info.plist").write_bytes(plistlib.dumps({"ArchiveVersion": 2, "CreationDate": datetime.datetime.now(), "Name": "Softfall", "SchemeName": "Softfall", "ApplicationProperties": facts}))
(work / "upload.plist").write_bytes(plistlib.dumps({"method": "developer-id", "destination": "upload", "signingStyle": "automatic", "teamID": team}))
E
    xcodebuild -exportArchive -archivePath "$archive" -exportOptionsPlist "$work/upload.plist" -exportPath "$work/up" -allowProvisioningUpdates | tail -2
  fi
  for _ in $(seq 60); do
    rm -rf "$work/done"
    xcodebuild -exportNotarizedApp -archivePath "$archive" -exportPath "$work/done" > "$work/log" 2>&1 && break
    grep -q "not ready for distribution" "$work/log" || { tail -20 "$work/log"; exit 1; }
    sleep 20
  done
  [ -d "$work/done/Softfall.app" ] || { echo "Apple is still checking it. Later: TEAM=$TEAM package/mac.sh finish"; exit 1; }
fi

xcrun stapler validate -q "$work/done/Softfall.app"
codesign --verify --deep --strict "$work/done/Softfall.app"
spctl -a "$work/done/Softfall.app"

rm -f dist/Softfall-mac-arm64.zip* dist/Softfall-mac-arm64.dmg*
ditto -c -k --keepParent "$work/done/Softfall.app" dist/Softfall-mac-arm64.zip
(cd dist && shasum -a 256 Softfall-mac-arm64.zip > Softfall-mac-arm64.zip.sha256)

dmg_stage="$work/dmg"
rm -rf "$dmg_stage"
mkdir -p "$dmg_stage"
cp -R "$work/done/Softfall.app" "$dmg_stage/"
ln -s /Applications "$dmg_stage/Applications"
hdiutil create -volname "Softfall" -srcfolder "$dmg_stage" -ov -format UDZO dist/Softfall-mac-arm64.dmg
dmg_sign=${SIGN_IDENTITY:-$(codesign -dvv "$work/done/Softfall.app" 2>&1 | sed -n 's/^Authority=\(Developer ID Application: .*\)/\1/p' | head -1)}
[ -n "$dmg_sign" ] || dmg_sign=$(security find-identity -v -p codesigning | sed -n 's/.*"\(Developer ID Application: .*\)"/\1/p' | head -1)
[ -n "$dmg_sign" ] || { echo "No Developer ID Application signing identity found to sign dist/Softfall-mac-arm64.dmg." >&2; exit 1; }
codesign --force --timestamp --sign "$dmg_sign" dist/Softfall-mac-arm64.dmg
codesign --verify --strict dist/Softfall-mac-arm64.dmg
notarize_item dist/Softfall-mac-arm64.dmg || {
  echo "Refusing to ship an unnotarized DMG. Set NOTARY_PROFILE, NOTARY_KEY/NOTARY_KEY_ID/NOTARY_ISSUER, or APPLE_ID/APPLE_PASSWORD with TEAM." >&2
  exit 1
}
xcrun stapler staple -q dist/Softfall-mac-arm64.dmg
xcrun stapler validate -q dist/Softfall-mac-arm64.dmg
(cd dist && shasum -a 256 Softfall-mac-arm64.dmg > Softfall-mac-arm64.dmg.sha256)
ls -l dist/Softfall-mac-arm64.zip* dist/Softfall-mac-arm64.dmg*
