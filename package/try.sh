#!/bin/bash
# Install the built packages in a clean container of each distribution and check that Softfall finds what it needs.
# usage: package/try.sh [--arch amd64|arm64] [image ...]
#        ARCH=arm64 package/try.sh [image ...]
set -uo pipefail
cd "$(dirname "$0")/.."
host_arch() {
  case "$(uname -m)" in
    aarch64|arm64) echo arm64 ;;
    *) echo amd64 ;;
  esac
}
ARCH=${ARCH:-$(host_arch)}
if [ "${1:-}" = "--arch" ]; then
  [ $# -ge 2 ] || { echo "Missing value for --arch (expected amd64 or arm64)." >&2; exit 2; }
  ARCH=$2
  shift 2
fi
case "$ARCH" in
  amd64) rpm_arch=x86_64 ;;
  arm64) rpm_arch=aarch64 ;;
  *) echo "Unsupported architecture: $ARCH (expected amd64 or arm64)." >&2; exit 2 ;;
esac
images=("$@")
if [ $# -eq 0 ]; then
  if [ "$ARCH" = arm64 ]; then
    images=(debian:13-slim ubuntu:24.04 ubuntu:26.04 fedora:latest opensuse/tumbleweed:latest)
  else
    images=(debian:13-slim ubuntu:24.04 ubuntu:26.04 fedora:latest archlinux:latest opensuse/tumbleweed:latest)
  fi
fi
bad=0
for image in "${images[@]}"; do
  case $image in
  debian*|ubuntu*) get="apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq /dist/softfall_*_${ARCH}.deb" ;;
  fedora*) get="dnf install -y -q /dist/softfall-*.fedora.${rpm_arch}.rpm" ;;
  archlinux*) get="pacman -Syu --noconfirm --noprogressbar && pacman -U --noconfirm --noprogressbar /dist/softfall-*-${rpm_arch}.pkg.tar.zst" ;;
  opensuse*) get="zypper -q --non-interactive --no-gpg-checks install --allow-unsigned-rpm /dist/softfall-*.suse.${rpm_arch}.rpm" ;;
  *) echo "Unknown distribution image: $image" >&2; bad=1; continue ;;
  esac
  log="dist/${ARCH}-${image//[:\/]/-}.log"
  if docker run --rm --platform "linux/${ARCH}" -v "$PWD/dist:/dist:ro" -v "$PWD/package/inside.py:/inside.py:ro" "$image" sh -c "logf=\$(mktemp); ($get) > \"\$logf\" 2>&1 || { tail -30 \"\$logf\"; rm -f \"\$logf\"; exit 1; }; rm -f \"\$logf\"; /usr/bin/python3 /inside.py" > "$log" 2>&1; then
    echo "ok    [$ARCH] $image  $(tail -1 "$log")"
  else
    echo "FAIL  [$ARCH] $image"; tail -30 "$log"; bad=1
  fi
done
exit $bad
