# Installation

Download the latest release package for your distribution from **[GitHub Releases](https://github.com/airoine/brother-center/releases)**.

---

## Ubuntu / Debian / Linux Mint (`.deb`)

```bash
sudo apt update
sudo apt install ./brother-center_*_all.deb
```

### Optional: Enable Searchable PDF (OCR)
Install either `ocrmypdf` (recommended, multi-page PDF OCR) or `tesseract-ocr` along with your language packs:

```bash
sudo apt install ocrmypdf tesseract-ocr-eng tesseract-ocr-fra tesseract-ocr-spa tesseract-ocr-deu
```

### Uninstall (Ubuntu / Debian)
```bash
sudo apt remove brother-center
# Optional: also remove saved user settings & scan profiles
rm -rf ~/.config/brother-center
```

---

## Fedora Workstation / GNOME (`.rpm`)

```bash
sudo dnf install ./brother-center-*-1.*.noarch.rpm
```

### Optional: Enable Searchable PDF (OCR)
```bash
sudo dnf install ocrmypdf tesseract-langpack-fra tesseract-langpack-spa tesseract-langpack-deu
```

### Uninstall (Fedora)
```bash
sudo dnf remove brother-center
# Optional: also remove saved user settings & scan profiles
rm -rf ~/.config/brother-center
```

---

## Build & Install from Source

### 1. Clone the repository
```bash
git clone https://github.com/airoine/brother-center.git
cd brother-center
```

### 2. Run directly without installing
Make sure the runtime dependencies are installed, then run:
```bash
./bin/brother-center
```

### 3. Build a `.deb` package (Ubuntu / Debian)
```bash
sudo apt install python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 \
  python3-cups python3-pil cups-ipp-utils sane-utils sane-airscan desktop-file-utils dpkg-dev
./build-deb.sh
sudo apt install ./dist/brother-center_*_all.deb
```

### 4. Build an `.rpm` package (Fedora)
```bash
sudo dnf install python3 python3-gobject gtk4 libadwaita \
  python3-cups python3-pillow cups-ipptool sane-backends sane-airscan \
  desktop-file-utils rpm-build python3-devel
./build-rpm.sh
sudo dnf install ./dist/brother-center-*.noarch.rpm
```
