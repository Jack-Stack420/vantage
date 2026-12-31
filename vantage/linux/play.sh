#!/bin/sh
# Starts a game so that Vantage can read its frame rate. In Steam: Properties > Launch options:  "/path/to/play.sh" %command%
# MangoHud is loaded into the game only while FPS is switched on in Vantage (Gaming screen) and MangoHud is installed.
# Otherwise the game starts exactly as it would without this file. MangoHud uses Vantage's own settings file, never yours.
conf="${XDG_CONFIG_HOME:-$HOME/.config}/vantage/MangoHud.conf"
first=
if [ -r "$conf" ]; then
    IFS= read -r first < "$conf"
fi
if [ "$first" = "# vantage: on" ] && command -v mangohud > /dev/null 2>&1; then
    unset MANGOHUD_CONFIG
    MANGOHUD_CONFIGFILE="$conf"
    export MANGOHUD_CONFIGFILE
    exec mangohud "$@"
fi
exec "$@"
