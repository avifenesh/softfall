#!/bin/bash
# Build the packages for every kind of distribution into dist/. Needs Python, glib-compile-schemas, and nfpm or Go.
# usage: package/build.sh [amd64|arm64 ...]
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(python3 -c 'import sys; sys.path.insert(0, "softfall"); import settings; print(settings.VERSION)')
export VERSION ARCH STAGE
pack() { if command -v nfpm > /dev/null; then nfpm "$@"; else go run github.com/goreleaser/nfpm/v2/cmd/nfpm@v2.49.2 "$@"; fi; }
rm -rf dist
mkdir -p dist
for ARCH in "${@:-amd64 arm64}"; do for ARCH in $ARCH; do
  STAGE=dist/stage-$ARCH
  app=$STAGE/usr/share/softfall
  mkdir -p "$app/softfall" "$app/shell/schemas" "$STAGE/usr/lib/softfall/bin" "$STAGE/usr/share/applications" "$STAGE/usr/share/icons/hicolor/scalable/apps" "$STAGE/usr/share/licenses/softfall"
  cp softfall/*.py softfall/gate.json "$app/softfall/"
  chmod 755 "$app/softfall/cli.py"
  cp shell/extension.js shell/drop.js shell/metadata.json shell/stylesheet.css "$app/shell/"
  cp shell/schemas/*.xml "$app/shell/schemas/"
  glib-compile-schemas --strict "$app/shell/schemas"
  cp softfall.svg "$app/"
  cp softfall.svg "$STAGE/usr/share/icons/hicolor/scalable/apps/softfall.svg"
  cp LICENSE "$STAGE/usr/share/licenses/softfall/"
  python3 package/stage.py "$STAGE" "$ARCH"
  for kind in deb archlinux fedora suse; do
    format=$kind extra=/dev/null
    case $kind in fedora|suse) format=rpm extra=package/$kind.yaml ;; esac
    cat package/nfpm.yaml "$extra" | sed "s|@STAGE@|$STAGE|" > "dist/$kind.yaml"
    machine=$ARCH
    [ $kind = deb ] || machine=$([ "$ARCH" = amd64 ] && echo x86_64 || echo aarch64)
    case $kind in
    deb) out=softfall_${VERSION}_$machine.deb ;;
    archlinux) out=softfall-$VERSION-1-$machine.pkg.tar.zst ;;
    *) out=softfall-$VERSION-1.$kind.$machine.rpm ;;
    esac
    pack package --config "dist/$kind.yaml" --packager $format --target "dist/$out"
  done
done; done
rm -rf dist/*.yaml dist/stage-*
(cd dist && for f in *; do sha256sum "$f" > "$f.sha256"; done)
ls -l dist
