#!/bin/bash
# Build the Mac app for a release: dist/Softfall-mac-arm64.zip with its checksum. Run it on a Mac with Apple silicon.
# softfall setup fetches both files from the release.
set -euo pipefail
cd "$(dirname "$0")/.."
mac/build.sh
mkdir -p dist
rm -f dist/Softfall-mac-arm64.zip*
ditto -c -k --keepParent mac/build/Softfall.app dist/Softfall-mac-arm64.zip
(cd dist && shasum -a 256 Softfall-mac-arm64.zip > Softfall-mac-arm64.zip.sha256)
ls -l dist/Softfall-mac-arm64.zip*
