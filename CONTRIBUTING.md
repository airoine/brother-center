# Contributing to Brother Center

Contributions (bug fixes, new Brother model support, translations, UI improvements) are very welcome!

## Development Setup

Install the system dependencies:

* **Ubuntu / Debian**:
  ```bash
  sudo apt install python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 \
    python3-cups python3-pil cups-ipp-utils sane-utils sane-airscan desktop-file-utils
  ```
* **Fedora**:
  ```bash
  sudo dnf install python3 python3-gobject gtk4 libadwaita \
    python3-cups python3-pillow cups-ipptool sane-backends sane-airscan desktop-file-utils rpm-build
  ```

## Updating or Adding a Translation

All translations are stored as plain UTF-8 JSON files in `brother_center/locales/`:

1. Copy `brother_center/locales/en.json` to `brother_center/locales/<lang>.json` (ISO 639-1 code such as `it`, `nl`, `pt`, `pl`).
2. Set `"_language_name"` to the native name of the language (e.g. `"Italiano"`).
3. Translate all string values and preserve every `{placeholder}` name unchanged.
4. Optionally add localized `GenericName[<lang>]`, `Comment[<lang>]`, and `Keywords[<lang>]` entries in `data/brother-center.desktop`.
5. Run the unit tests to automatically verify that every key and `{placeholder}` matches `en.json`.

## Checks Before Opening a Pull Request

```bash
python3 -m compileall -q brother_center bin/brother-center tests
python3 -m unittest discover -s tests -v
desktop-file-validate data/brother-center.desktop
./build-deb.sh
```

## Releasing a New Version

1. Bump `__version__` in `brother_center/__init__.py`.
2. Create and push an annotated Git tag (e.g. `v1.2.0`):
   ```bash
   git tag -a v1.2.0 -m "Release v1.2.0"
   git push origin v1.2.0
   ```
   GitHub Actions will automatically run the test suite, build the `.deb` package, and publish the GitHub Release.
