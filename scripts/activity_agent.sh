#!/bin/sh
# Instala o quita la captura horaria de pantalla (doc 18 §4.2). Uso: install | uninstall
set -eu
label="com.kos.activity-capture"
plist="$HOME/Library/LaunchAgents/$label.plist"
dir="$HOME/.kos/activity"
domain="gui/$(id -u)"

launchctl bootout "$domain/$label" 2>/dev/null || true
if [ "$1" = "uninstall" ]; then
  rm -f "$plist"
  echo "Captura desinstalada. Los datos siguen en $dir"
  exit 0
fi

mkdir -p "$dir" "$HOME/Library/LaunchAgents"
chmod 700 "$dir"
cp "$(dirname "$0")/activity_capture.py" "$dir/capture.py"
cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/python3</string><string>$dir/capture.py</string></array>
  <key>StartInterval</key><integer>3600</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardErrorPath</key><string>$dir/capture.err</string>
</dict>
</plist>
PLIST
launchctl bootstrap "$domain" "$plist"
echo "Captura instalada: cada hora, en $dir/pmset.log"
