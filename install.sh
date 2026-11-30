#!/bin/sh
# Adds G560 Hub to your user account (no root). Run again after moving this folder.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
bin="$HOME/.local/bin"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
icons="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
mkdir -p "$bin" "$apps" "$icons"

cat > "$bin/g560-lights" <<LAUNCH
#!/bin/sh
PYTHONPATH="$here" exec python3 -P -m g560_lights "\$@"
LAUNCH
chmod +x "$bin/g560-lights"
sed "s|^Exec=g560-lights|Exec=$bin/g560-lights|" "$here/data/io.g560lights.App.desktop" > "$apps/io.g560lights.App.desktop"
cp "$here/data/g560-lights.svg" "$icons/"
echo "Installed. Open \"G560 Hub\" from your launcher, or run: $bin/g560-lights"

command -v grim >/dev/null || echo "
Screen sync needs grim:
  sudo pacman -S --needed grim"
[ -e /etc/udev/rules.d/70-g560-lights.rules ] || echo "
Lights need permission to reach the speakers (then replug the USB cable):
  sudo cp '$here/data/70-g560-lights.rules' /etc/udev/rules.d/ && sudo udevadm control --reload-rules"
