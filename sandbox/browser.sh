#!/bin/sh
# `browser http://localhost:3000` opens Chromium on the sandbox's virtual desktop (runs as root, so --no-sandbox).
chromium --no-sandbox --disable-dev-shm-usage --no-first-run --no-default-browser-check \
    --password-store=basic --user-data-dir=/tmp/chromium "$@" >/tmp/browser.log 2>&1 &
