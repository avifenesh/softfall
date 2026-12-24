#!/bin/bash
# Build the Mac app for a release, signed with a Developer ID and notarized by Apple: dist/Softfall-mac-arm64.zip with its checksum.
# Run it in a terminal on a Mac with Apple silicon, where Xcode is signed in to the team. Xcode makes the certificate itself.
# Upload both files to the release before it is published: softfall setup fetches them there.
# usage: TEAM=ABCDE12345 package/mac.sh          build, sign and send it to Apple
#        TEAM=ABCDE12345 package/mac.sh finish   the rest, when Apple took longer than this waits
set -euo pipefail
cd "$(dirname "$0")/.."
: "${TEAM:?Name your Apple team in TEAM}"
export TEAM
work=dist/mac archive=dist/mac/Softfall.xcarchive
if [ "${1:-}" != finish ]; then
  mac/build.sh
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
xcrun stapler validate -q "$work/done/Softfall.app"
codesign --verify --deep --strict "$work/done/Softfall.app"
spctl -a "$work/done/Softfall.app"
rm -f dist/Softfall-mac-arm64.zip*
ditto -c -k --keepParent "$work/done/Softfall.app" dist/Softfall-mac-arm64.zip
(cd dist && shasum -a 256 Softfall-mac-arm64.zip > Softfall-mac-arm64.zip.sha256)
ls -l dist/Softfall-mac-arm64.zip*
