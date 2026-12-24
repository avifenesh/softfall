#!/bin/bash
# Install the built packages in a clean container of each distribution and check that Softfall finds what it needs.
# usage: package/try.sh [image ...]
set -uo pipefail
cd "$(dirname "$0")/.."
images=("$@")
[ $# -gt 0 ] || images=(debian:13-slim ubuntu:24.04 ubuntu:26.04 fedora:latest archlinux:latest opensuse/tumbleweed:latest)
bad=0
for image in "${images[@]}"; do
  case $image in
  debian*|ubuntu*) get='apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq /dist/softfall_*_amd64.deb' ;;
  fedora*) get='dnf install -y -q /dist/softfall-*.fedora.x86_64.rpm' ;;
  archlinux*) get='pacman -Syu --noconfirm --noprogressbar && pacman -U --noconfirm --noprogressbar /dist/softfall-*-x86_64.pkg.tar.zst' ;;
  opensuse*) get='zypper -q --non-interactive --no-gpg-checks install --allow-unsigned-rpm /dist/softfall-*.suse.x86_64.rpm' ;;
  esac
  log=dist/${image//[:\/]/-}.log
  if docker run --rm -v "$PWD/dist:/dist:ro" -v "$PWD/package/inside.py:/inside.py:ro" "$image" sh -c "($get) > /tmp/log 2>&1 || { tail -30 /tmp/log; exit 1; }; /usr/bin/python3 /inside.py" > "$log" 2>&1; then
    echo "ok    $image  $(tail -1 "$log")"
  else
    echo "FAIL  $image"; tail -30 "$log"; bad=1
  fi
done
exit $bad
