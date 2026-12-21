#!/bin/sh
set -u
MODE=${1:?usage: run_gui.sh sway|weston|x11}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${PYTHON:-python3}
RT=$(mktemp -d)
chmod 700 "$RT"
exec env -i HOME="$HOME" PATH="$PATH" XDG_RUNTIME_DIR="$RT" LANG=C.UTF-8 MODE="$MODE" HERE="$HERE" PY="$PY" \
  dbus-run-session -- sh -c '
case "$MODE" in
  sway)
    WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 sway -c "$HERE/sway.cfg" >"$XDG_RUNTIME_DIR/compositor.log" 2>&1 &
    COMP=$!; sleep 2
    export SWAYSOCK=$(ls "$XDG_RUNTIME_DIR"/sway-ipc.* | head -1) WAYLAND_DISPLAY=wayland-1 GDK_BACKEND=wayland ;;
  weston)
    weston --backend=headless --renderer=pixman -S wayland-5 --idle-time=0 >"$XDG_RUNTIME_DIR/compositor.log" 2>&1 &
    COMP=$!; sleep 2
    export WAYLAND_DISPLAY=wayland-5 GDK_BACKEND=wayland ;;
  x11)
    Xvfb :77 -screen 0 1280x800x24 >"$XDG_RUNTIME_DIR/compositor.log" 2>&1 &
    COMP=$!; sleep 1.5
    export DISPLAY=:77 GDK_BACKEND=x11 ;;
esac
export GSK_RENDERER=cairo GTK_A11Y=none GDK_DEBUG=no-portals
timeout 180 "$PY" "$HERE/test_gui.py" "$MODE"; code=$?
for p in $(pgrep -x xclip; pgrep -x wl-copy); do
  grep -qz "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" /proc/$p/environ 2>/dev/null && kill $p
done
kill $COMP 2>/dev/null
[ $code -ne 0 ] && cat "$XDG_RUNTIME_DIR/compositor.log"
exit $code'
