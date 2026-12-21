# Translations & Development

## Adding or Updating a Language

All UI translations are stored as standalone UTF-8 JSON files in `brother_center/locales/`:

* `en.json` — English (source / fallback)
* `fr.json` — Français
* `es.json` — Español
* `de.json` — Deutsch

### Steps to add a new language (e.g., Italian `it`)
1. Copy `brother_center/locales/en.json` to `brother_center/locales/it.json`.
2. Change `"_language_name"` to `"Italiano"`.
3. Translate all string values, keeping every `{placeholder}` intact (for example `{job_id}`, `{count}`, `{ip}`).
4. Optionally add localized `GenericName[it]`, `Comment[it]`, and `Keywords[it]` lines in `data/brother-center.desktop`.
5. Run the unit tests to verify 100% key and placeholder parity:
   ```bash
   python3 -m unittest discover -s tests -v
   ```

New `.json` files in `brother_center/locales/` are discovered automatically at startup — no Python code changes are required.

---

## Running Checks Locally

```bash
# 1. Python syntax check
python3 -m compileall -q brother_center bin/brother-center tests

# 2. Offline unit tests (no physical printer required)
python3 -m unittest discover -s tests -v

# 3. Validate the .desktop launcher file
desktop-file-validate data/brother-center.desktop

# 4. Build packages
./build-deb.sh   # Ubuntu / Debian -> dist/brother-center_<ver>_all.deb
./build-rpm.sh   # Fedora          -> dist/brother-center-<ver>-1.*.noarch.rpm
```

---

## Creating a New Release

GitHub Actions automatically tests on Ubuntu and Fedora, builds both `.deb` and `.rpm` packages, and publishes a GitHub Release whenever a `v*` tag is pushed:

```bash
# 1. Bump __version__ in brother_center/__init__.py
# 2. Commit your changes
git add .
git commit -m "Release v1.4.0: ..."
git push origin main

# 3. Tag and push
git tag -a v1.4.0 -m "Release v1.4.0"
git push origin v1.4.0
```
