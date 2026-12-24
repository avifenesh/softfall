#!/bin/bash
# Build Softfall for the Mac, put it in ~/Applications and set up its voice programs.
# Needs Xcode's command line tools and uv.
set -euo pipefail
cd "$(dirname "$0")"
uv run --quiet --no-project --python 3.12 ../softfall/cli.py setup --no-app
mkdir -p "$HOME/Applications"
./build.sh
pkill -x Softfall || true
# macOS ties permissions to the signature. After a change, old entries look allowed but do nothing, so Softfall's own are cleared.
signer() { codesign -dvv "$1" 2>&1 | grep -m1 '^Authority=' || echo none; }
old="$HOME/Applications/Softfall.app"
if [ -d "$old" ] && { [ "$(signer "$old")" != "$(signer build/Softfall.app)" ] || [ "$(signer "$old")" = none ]; }; then
  tccutil reset All io.softfall.Softfall > /dev/null || true
fi
rsync -a --delete build/Softfall.app/ "$HOME/Applications/Softfall.app/"
# One Softfall on this Mac: a second copy would show up in Spotlight.
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -u "$PWD/build/Softfall.app" 2> /dev/null || true
rm -r build
open "$HOME/Applications/Softfall.app"
echo "Installed and opened. Allow the three permissions it asks for. Control Shift Space opens and closes the orb."
