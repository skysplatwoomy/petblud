#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"

gtk_check='import gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk'

# Conda and other virtual environments may provide `gi` without the GTK 3
# typelib. Prefer the distro interpreter when it has the complete GTK stack.
if [ -n "${PYTHON:-}" ]; then
  python_bin=$PYTHON
elif /usr/bin/python3 -c "$gtk_check" >/dev/null 2>&1; then
  python_bin=/usr/bin/python3
elif python3 -c "$gtk_check" >/dev/null 2>&1; then
  python_bin=python3
else
  echo "Could not find a Python interpreter with GTK 3 support." >&2
  echo "Install it with:" >&2
  echo "  sudo apt update && sudo apt install -y python3-gi gir1.2-gtk-3.0" >&2
  echo "Or set PYTHON to a GTK-capable Python executable." >&2
  exit 1
fi

if ! "$python_bin" -c "$gtk_check" >/dev/null 2>&1; then
  echo "Python interpreter '$python_bin' does not provide GTK 3." >&2
  echo "Unset PYTHON or point it to a GTK-capable Python executable." >&2
  exit 1
fi

exec "$python_bin" xfce_pet.py --spawn
