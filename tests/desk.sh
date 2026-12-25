#!/bin/bash
# Run a command inside a private headless GNOME session.
# /dev/uinput and /dev/input are hidden, so nothing here can touch the real desktop.
# usage: desk.sh COMMAND [ARGS...]     env: SIZE=2560x1600 DESKTOP=GNOME, X11, KDE or Hyprland
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$HOME/.cache/softfall/desk
rm -rf -- "$HOME/.cache/softfall/desk"
mkdir -p "$base"/{run,home,config/glib-2.0/settings,cache,state,etc,services,data/gnome-shell/extensions}
chmod 700 "$base/run"
mkdir -p "$base/data/softfall" && echo "${WELCOME:-done}" > "$base/data/softfall/welcome"  # WELCOME=0: a new person
cp -r "$HOME/.local/share/gnome-shell/extensions/computer-use-linux@avifenesh.dev" "$base/data/gnome-shell/extensions/"
ln -s "$(dirname "$here")/shell" "$base/data/gnome-shell/extensions/softfall@avifenesh"
glib-compile-schemas "$(dirname "$here")/shell/schemas"
cp /usr/share/dbus-1/services/org.a11y.Bus.service "$base/services/"
# No quick settings: its volume control connects to X11 from the shell's own main loop and deadlocks.
mkdir -p "$base/data/gnome-shell/modes"
echo '{"parentMode":"user","hasOverview":false,"panel":{"left":[],"center":["dateMenu"],"right":[]}}' > "$base/data/gnome-shell/modes/softfall.json"
cat > "$base/config/glib-2.0/settings/keyfile" <<EOF
[org/gnome/shell]
enabled-extensions=['computer-use-linux@avifenesh.dev', 'softfall@avifenesh']
disable-user-extensions=false
welcome-dialog-last-shown-version='99'
[org/gnome/desktop/interface]
color-scheme='prefer-dark'
toolkit-accessibility=true
[org/gnome/desktop/background]
picture-options='none'
color-shading-type='vertical'
primary-color='${SKY:-#20294d}'
secondary-color='${GROUND:-#7d8fc4}'
[org/gnome/desktop/session]
idle-delay=uint32 0
[org/gnome/desktop/lockdown]
disable-lock-screen=true
[org/gnome/mutter]
experimental-features=['scale-monitor-framebuffer']
EOF
for kind in session system; do
  cat > "$base/run/$kind.conf" <<EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>$kind</type><auth>EXTERNAL</auth><listen>unix:path=$base/run/$kind-bus</listen>
$([ $kind = session ] && echo "<servicedir>$base/services</servicedir>")
<policy context="default"><allow user="*"/><allow own="*"/><allow send_destination="*"/><allow receive_sender="*"/></policy></busconfig>
EOF
done
# unshare instead of bwrap: Ubuntu's rules for bwrap stop programs inside it, such as Chrome, from making their own sandbox.
export DESKTOP="${DESKTOP:-GNOME}" SIZE="${SIZE:-2560x1600}" DESK="$base" SELF="$here/desk-inner.sh"
exec unshare --user --map-root-user --mount --pid --fork --kill-child --mount-proc bash -c '
  set -e
  mount --bind /dev/null /dev/uinput
  for dir in /dev/input /dev/snd /dev/shm /tmp; do mount -t tmpfs none "$dir"; done
  # The path of a socket has at most 107 letters, and Hyprland needs 76 of them for its own part.
  mkdir /tmp/run && mount --bind "$DESK/run" /tmp/run
  exec unshare --user --map-user=$0 --map-group=$1 \
    env -u WAYLAND_DISPLAY -u DISPLAY -u XAUTHORITY -u AT_SPI_BUS_ADDRESS -u GNOME_SETUP_DISPLAY \
    DBUS_SESSION_BUS_ADDRESS="unix:path=$DESK/run/session-bus" DBUS_SYSTEM_BUS_ADDRESS="unix:path=$DESK/run/system-bus" \
    XDG_RUNTIME_DIR=/tmp/run XDG_CONFIG_HOME="$DESK/config" XDG_CACHE_HOME="$DESK/cache" XDG_STATE_HOME="$DESK/state" \
    XDG_DATA_HOME="$DESK/data" XDG_CONFIG_DIRS="$DESK/etc" XDG_DATA_DIRS="$DESK/data:/usr/local/share:/usr/share" \
    GSETTINGS_BACKEND=keyfile XDG_CURRENT_DESKTOP="$DESKTOP" XDG_SESSION_TYPE="$([ "$DESKTOP" = X11 ] && echo x11 || echo wayland)" GDK_DEBUG=no-portals GTK_IM_MODULE=wayland SOFTFALL_TEST=1 \
    "$SELF" "${@:2}"' "$(id -u)" "$(id -g)" "$@"
