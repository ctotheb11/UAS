#!/usr/bin/env bash
# UAS cockpit installer for Linux (Mint/Ubuntu/Debian).
# Run from inside the cloned repo:   bash install.sh
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(pwd)"

echo "== UAS cockpit install in $REPO =="

# python3 + venv (needs sudo once if missing)
if ! python3 -c "import venv, ensurepip" 2>/dev/null; then
  echo "python3-venv is missing; installing (you'll be asked for your password)..."
  sudo apt-get update -y && sudo apt-get install -y python3-venv python3-pip
fi

# virtualenv + deps
python3 -m venv .venv
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

# serial port access for the ESP32 bridge (ELRS builds) — takes effect after re-login
if ! id -nG "$USER" | grep -qw dialout; then
  echo "Adding $USER to 'dialout' for USB serial (log out/in once to apply)..."
  sudo usermod -aG dialout "$USER" || true
fi

# launcher
cat > "$REPO/cockpit.sh" <<EOF
#!/usr/bin/env bash
cd "$REPO" && exec "$REPO/.venv/bin/python" -m cockpit "\$@"
EOF
chmod +x "$REPO/cockpit.sh"
mkdir -p "$HOME/.local/bin"
ln -sf "$REPO/cockpit.sh" "$HOME/.local/bin/uas-cockpit"

# video receiver launcher
cat > "$REPO/receiver.sh" <<EOF
#!/usr/bin/env bash
cd "$REPO" && exec "$REPO/.venv/bin/python" -m receiver "\$@"
EOF
chmod +x "$REPO/receiver.sh"
ln -sf "$REPO/receiver.sh" "$HOME/.local/bin/uas-receiver"

# desktop menu entries
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/uas-receiver.desktop" <<EOF
[Desktop Entry]
Name=UAS Receiver
Comment=Live video from the UAS fleet
Exec=$REPO/receiver.sh
Terminal=true
Type=Application
Categories=Utility;Video;
EOF
cat > "$HOME/.local/share/applications/uas-cockpit.desktop" <<EOF
[Desktop Entry]
Name=UAS Cockpit
Comment=Keyboard cockpit for the UAS fleet
Exec=$REPO/cockpit.sh
Terminal=true
Type=Application
Categories=Utility;
EOF

echo
echo "Done. Start it with:  uas-cockpit   (or 'UAS Cockpit' in the app menu)"
echo "Tab switches aircraft (sim / skyrider / micro24 / longrange900)."
echo "Video:  uas-receiver   (Tab feeds, G grid, R record, P snapshot)"
