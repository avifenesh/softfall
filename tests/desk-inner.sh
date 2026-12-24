#!/bin/bash
set -uo pipefail
run=$XDG_RUNTIME_DIR
for kind in session system; do
  dbus-daemon --config-file="$run/$kind.conf" --nofork --nopidfile 2>"$run/$kind.log" &
  while ! [ -S "$run/$kind-bus" ]; do sleep 0.05; done
done
if [ "$DESKTOP" != GNOME ]; then
  unset GTK_IM_MODULE GSETTINGS_BACKEND
  gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.freedesktop.DBus.Properties.Set org.a11y.Status IsEnabled '<true>' >/dev/null
  case $DESKTOP in
  X11)
    Xvfb :77 -screen 0 "${SIZE}x24" -nolisten tcp >"$run/shell.log" 2>&1 &
    export DISPLAY=:77 GDK_BACKEND=x11
    sleep 1
    printf 'font pango:sans 10\nworkspace_layout tabbed\n' >"$run/i3.conf"
    i3 -c "$run/i3.conf" >"$run/wm.log" 2>&1 &
    [ -n "${BARE:-}" ] || picom --backend xrender >"$run/picom.log" 2>&1 & ;;
  KDE)
    kwin_wayland --virtual --width "${SIZE%x*}" --height "${SIZE#*x}" --no-lockscreen --socket softfall-0 >"$run/shell.log" 2>&1 &
    export WAYLAND_DISPLAY=softfall-0 ;;
  Hyprland)
    printf 'monitor=,%s@60,0x0,1\nmisc { disable_hyprland_logo = true }\necosystem { no_update_news = true }\n' "$SIZE" >"$run/hypr.conf"
    # It needs a compositor to draw into.
    dbus-run-session -- kwin_wayland --virtual --width "${SIZE%x*}" --height "${SIZE#*x}" --no-lockscreen --socket softfall-0 >"$run/kwin.log" 2>&1 &
    sleep 2
    env -u DISPLAY WAYLAND_DISPLAY=softfall-0 Hyprland --config "$run/hypr.conf" >"$run/shell.log" 2>&1 &
    for _ in $(seq 50); do ls "$run"/wayland-*.lock "$run"/hypr/*/.socket.sock >/dev/null 2>&1 && break; sleep 0.1; done
    export WAYLAND_DISPLAY=$(basename "$(ls "$run"/wayland-*.lock | head -1)" .lock) HYPRLAND_INSTANCE_SIGNATURE=$(ls "$run/hypr" | head -1) ;;
  esac
  sleep 2
  "$@"
  exit
fi
gnome-shell --headless --unsafe-mode --mode=softfall --virtual-monitor "$SIZE" --wayland-display softfall-0 >"$run/shell.log" 2>&1 &
export WAYLAND_DISPLAY=softfall-0
for _ in $(seq 100); do
  gdbus call --session --timeout 1 --dest org.gnome.Shell --object-path /org/gnome/Shell --method org.gnome.Shell.Eval 'Main.layoutManager._startingUp' 2>/dev/null | grep -q false && break
  sleep 0.1
done
export DISPLAY=$(sed -n "s/.*Using public X11 display \(:[0-9]*\).*/\1/p" "$run/shell.log" | head -1)
export XAUTHORITY=$(ls "$run"/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
"$@"
