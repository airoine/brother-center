# Brother Center

An all-in-one **GTK 4 / Libadwaita** desktop utility **and built-in MCP Server (`brother-center-mcp`)** for managing **Brother** network and USB multifunction printers on **Ubuntu (24.04 / 26.04 LTS)**, **Debian**, and **Fedora (GNOME)** — a clean, native Linux alternative to *Brother iPrint&Scan* that you can also control directly from AI agents.

**Available languages:** English (`en`), Français (`fr`), Español (`es`), Deutsch (`de`) — automatically follows your system language, with an optional override in Settings.

> Full guides, MCP setup examples, screenshots, and troubleshooting are available in the **[Project Wiki](https://github.com/airoine/brother-center/wiki)**.

![Brother Center Dashboard](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/dashboard.png)

![Brother Center Dashboard — Dark Mode](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/dashboard-dark.png)

---

## 🤖 Built-in MCP Server — Control Your Printer & Scanner from AI Agents

Brother Center ships with a zero-dependency **Model Context Protocol (MCP)** server (`brother-center-mcp`, JSON-RPC 2.0 over local `stdio`, **zero open network ports**). Connect it to **Antigravity**, **Claude Desktop**, **Cursor**, **Gemini CLI**, or any MCP-compatible client to let your AI assistant interact directly with your real printer and scanner.

### What Can You Ask Your AI Agent?

* **Scan & organize automatically**:
  > *"Scan the invoice currently on my Brother scanner as a compact `< 2 MB` PDF with the Clean Document filter, read the vendor and date, and file it in `~/Documents/Invoices`."*
* **Print from other tools (Gmail, Docs, local files)**:
  > *"Print the latest email I received from Amazon on my Brother printer."*
  > *"Print pages 1–3 of `report.pdf` in grayscale, two-sided."*
* **Monitor consumables & counters**:
  > *"How much magenta toner do I have left, and how many pages have I printed in total?"*
* **Manage the print queue**:
  > *"List my active print jobs and cancel job #42."*

### Quick MCP Setup (30 Seconds)

After installing Brother Center (`.deb` or `.rpm`), copy the JSON snippet from **Settings → System Diagnostics → MCP Server → Copy JSON** (or run `brother-center-mcp --print-config`), and add it to your MCP client config:

```json
{
  "mcpServers": {
    "brother-center": {
      "command": "brother-center-mcp"
    }
  }
}
```

* **Antigravity**: add to `~/.gemini/config/mcp_config.json` (then check **Additional Options `...` → MCP Servers**).
* **Claude Desktop / Cursor / Gemini CLI**: add to your client's `mcpServers` JSON configuration.

### Built-in Safety Guardrails

* **Read-only mode (`--read-only`)**: exposes only the 6 monitoring & discovery tools and blocks all physical print, scan, and CUPS write calls server-side.
* **Copy cap (`--max-copies N`, default `10`)**: prevents runaway print jobs from wasting paper.
* **`dry_run: true`**: supported by both `print_file` and `scan_document` to validate inputs without printing paper or triggering hardware.
* **100% local `stdio`**: no HTTP server, no exposed port, no cloud relay.

👉 See the **[MCP Server Wiki Guide](https://github.com/airoine/brother-center/wiki/MCP-Server)** for the full list of all **10 MCP tools**, CLI flags, client paths, and prompt examples.

---

## Desktop Application Features

* **Compact 2-Column Control Center Dashboard**: live printer status (LCD message, Ready / Sleep / Printing state, uptime) with a persistent status indicator in the header bar, one-click **Print / Scan** shortcuts, color-coded toner/ink supply bars, CUPS print queue (cancel jobs, pause/resume), CMYK/monochrome test page generator, desktop alerts (low supply, paper jam/empty), and one-click access to the printer's embedded Web Interface.
* **Vendor-Independent Counters & Maintenance (SNMP RFC 3805)**: automatically displays total printed pages, serial number, loaded paper trays, and extended maintenance units (drums, belt unit, fuser, waste toner box) in a compact 2-column grid using standard Printer-MIB OIDs — silently hidden if SNMP is unavailable or on USB-only printers.
* **Ergonomic 2-Column Printing**: dedicated drag-and-drop dropzone, image thumbnails in the file queue, Ubuntu Files **"Open With Brother Center"** (`brother-center file.pdf`), 1-click segmented toggles for Color/B&W and Two-sided printing, collapsible **Advanced Options** (paper type, dynamic tray selection, **N-up** 1/2/4, scaling, orientation), and a **pinned Print footer** always visible without scrolling.
* **Powerful Scanning, Manual Duplex & `< 2 MB` PDF Export**:
  * Prefers **stable direct AirScan / eSCL TCP URIs** (immune to ephemeral `e0`/`w1` index shifts, mDNS timeouts, and UFW/firewall WS-Discovery blocks) with automatic stale-device recovery, plus full support for official Brother drivers (**brscan3 / brscan4 / brscan5**, network & USB).
  * **Guided Manual 2-Sided ADF (`2-sided`)**: scans front pages (`1, 3, 5...`), prompts you to flip the stack, scans back pages (`6, 4, 2...`), and automatically interleaves them in exact order (`1, 2, 3, 4, 5, 6`).
  * **PDF Size & Quality Presets**: choose **Balanced**, **Compact / Email (`< 2 MB` adaptive compression)**, or **Original**, with optional **Searchable PDF (OCR)** (`ocrmypdf` / `tesseract`), final file size shown in the toast, and a one-click **Open folder** button.
  * **Reversible Clean Document filter**: whitens dull paper backgrounds and sharpens text in 1 click while preserving colors.
  * 1-click segmented controls (Flatbed/ADF/2-sided, Color/Gray/B&W, 100–600 DPI), saved quick profiles, interactive **preview zoom**, **multi-page thumbnail strip** with reordering, **crop**, ±90° rotation, **clipboard image copy (`Ctrl+C`)**, **global keyboard shortcuts**, **Photocopy dialog** (copies, duplex, **2-on-1 ID Card layout**), pinned **Scan** & **Export** footers, and a non-blocking top error banner.
* **Settings, Themes & Diagnostics**: 2-column layout with automatic discovery or fixed IP override, **Appearance selector (`Auto` / `Light` / `Dark`)** with instant switching, interface language selector, desktop notifications toggle, auto-refresh interval, default scan folder, system tool diagnostics, and one-click **Copy JSON** for the MCP server.

---

## Compatibility

* **Operating Systems**: Ubuntu 24.04 LTS, Ubuntu 26.04 LTS, Debian 12/13, Linux Mint 22+, **Fedora Workstation (GNOME)**, and derivatives.
* **Printers**: designed for modern Brother network multifunction printers (`DCP-L`, `MFC-L`, `HL-L`, `DCP-J`, `MFC-J` series supporting **IPP Everywhere** / **AirPrint** / **eSCL**), and compatible with older models via CUPS and `brscan3`/`brscan4`/`brscan5`.

## Installation

### 1. From GitHub Releases (recommended)

Download the latest package from [Releases](https://github.com/airoine/brother-center/releases):

* **Ubuntu / Debian / Linux Mint (`.deb`)**:
  ```bash
  sudo apt install ./brother-center_*_all.deb
  ```
* **Fedora Workstation / GNOME (`.rpm`)**:
  ```bash
  sudo dnf install ./brother-center-*-1.*.noarch.rpm
  ```

Both **`brother-center`** (desktop app) and **`brother-center-mcp`** (MCP server) are installed automatically.

### 2. From Source

```bash
git clone https://github.com/airoine/brother-center.git
cd brother-center

# Ubuntu / Debian:
./build-deb.sh && sudo apt install ./dist/brother-center_*_all.deb

# Fedora:
./build-rpm.sh && sudo dnf install ./dist/brother-center-*.noarch.rpm
```

Or run directly without installing the package:

```bash
./bin/brother-center      # Desktop GUI
./bin/brother-center-mcp  # MCP stdio server
```

### 3. Uninstall

* **Ubuntu / Debian / Linux Mint**:
  ```bash
  sudo apt remove brother-center
  ```
* **Fedora**:
  ```bash
  sudo dnf remove brother-center
  ```
* *(Optional)* Remove user settings and saved scan profiles:
  ```bash
  rm -rf ~/.config/brother-center
  ```

## Translations

Translations live as standalone JSON files in [`brother_center/locales/`](brother_center/locales/):

* [`en.json`](brother_center/locales/en.json) — English (fallback)
* [`fr.json`](brother_center/locales/fr.json) — Français
* [`es.json`](brother_center/locales/es.json) — Español
* [`de.json`](brother_center/locales/de.json) — Deutsch

To improve an existing translation or add a new language:
1. Copy `brother_center/locales/en.json` to `brother_center/locales/<iso_code>.json` (e.g. `it.json`, `pt.json`, `nl.json`).
2. Update `"_language_name"` to the native language name and translate all values while keeping `{placeholders}` intact.
3. Run `python3 -m unittest discover -s tests -v` to verify key and placeholder parity, then open a Pull Request!

New locale files are discovered automatically at runtime and appear in **Settings → Interface language**.

## System Dependencies

Installed automatically by `apt` or `dnf` (zero extra dependencies required for the MCP server):

* **Ubuntu / Debian**: `python3`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `python3-cups`, `python3-pil`, `cups-ipp-utils`, `sane-utils`, `sane-airscan` (optional OCR: `ocrmypdf` or `tesseract-ocr`).
* **Fedora**: `python3`, `python3-gobject`, `gtk4`, `libadwaita`, `python3-cups`, `python3-pillow`, `cups-ipptool`, `sane-backends`, `sane-airscan` (optional OCR: `ocrmypdf` or `tesseract`).

## License

Licensed under the [GNU General Public License v3.0](LICENSE).

> *Brother Center is an independent open-source project and is not affiliated with or endorsed by Brother Industries, Ltd.*
