#!/bin/sh
# Container entrypoint: starts the virtual desktop on :99 (VNC on 127.0.0.1:5900, no password: it is only reachable
# from inside the container), then idles. Agents' GUI apps and browsers appear on it because DISPLAY=:99.
export DISPLAY=:99
GEOMETRY="${DESKTOP_GEOMETRY:-1280x800}"

(
  while true; do
    rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
    Xvnc :99 -geometry "$GEOMETRY" -depth 24 -SecurityTypes None -AlwaysShared -interface 127.0.0.1 \
         -rfbport 5900 -nolisten tcp >/tmp/xvnc.log 2>&1
    sleep 1
  done
) &

i=0
while [ ! -S /tmp/.X11-unix/X99 ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done

( while true; do fluxbox >/tmp/fluxbox.log 2>&1; sleep 1; done ) &

exec sleep infinity
