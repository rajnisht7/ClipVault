# ClipVault 📋

A modern, native clipboard history manager for Linux built with GTK4 and libadwaita.

## Features

- 🔍 **Search** clipboard history instantly
- 🖼️ **Image support** — saves copied images too
- 📌 **Pin** important clips so they're never lost
- 🗑️ **Delete** individual clips or clear all at once
- 💾 Persistent history using SQLite
- 🎨 Native GTK4/libadwaita UI (follows your system theme)
- 📱 **Phone sync** — scan a QR code to send text and images between your phone and PC
- ✅ Wayland + X11 support (copies are saved in the background on KDE Plasma, Sway, Hyprland and other desktops with clipboard data-control)

## Installation

### From GitHub Releases
Download `ClipVault-<version>.flatpak` from the [latest release](https://github.com/rajnisht7/ClipVault/releases/latest), then:
```bash
flatpak install --user ClipVault-<version>.flatpak
flatpak run io.github.rajnisht7.ClipVault
```

### From source
```bash
git clone https://github.com/rajnisht7/ClipVault
cd ClipVault/src
pip install .
clipvault
```

## Phone sync

Click the phone icon and scan the QR code with your phone. Both devices must be on the same Wi-Fi. If your phone can't connect, allow the port shown in the app through your firewall, for example `sudo ufw allow 8765/tcp` or `sudo firewall-cmd --add-port=8765/tcp`.

## Requirements

- Python 3.10+
- GTK 4
- libadwaita
- PyGObject
- websockets 13+, qrcode, Pillow
- wl-clipboard (optional, for background capture on Wayland)

## Building Flatpak locally

```bash
flatpak install flathub org.gnome.Platform//51 org.gnome.Sdk//51
flatpak-builder --user --install --force-clean build-dir flatpak/io.github.rajnisht7.ClipVault.yml
flatpak run io.github.rajnisht7.ClipVault
```

## Tests

```bash
python3 tests/test_core.py
tests/run_gui.sh sway    # also: x11, weston
```

## License

GPL-3.0-or-later
