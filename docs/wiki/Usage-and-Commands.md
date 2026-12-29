# Usage & CLI Commands

## Launching Brother Center

### From the desktop launcher
Open your GNOME / Ubuntu application menu and search for **Brother Center**.

### From the terminal
```bash
brother-center
```

### Open files directly in the Print tab (CLI or "Open With")
You can pass one or more files (PDF, PNG, JPEG, TXT) directly on the command line:

```bash
brother-center document.pdf
brother-center report.pdf photo.png
```

In **Files (Nautilus)**, right-click any PDF or image and choose **Open With → Brother Center**. The app opens directly on the **Print** tab with your files queued.

---

## Main Tabs Overview

Across all four tabs, the header bar shows a live **printer status pill** (click it to jump back to the Dashboard) and a global **Refresh** button. Errors appear in a dismissible **top banner** so they never cover the pinned bottom action bars.

### 1. Dashboard (2-Column Control Center)
* Displays live printer status (Ready, Sleep, Printing, Paused), LCD screen message, and uptime via **direct IPP**.
* Quick shortcuts right in the hero card: **Print**, **Scan**, **Test Page** (CMYK or monochrome), **Pause / Resume**, **Brother Web Interface**, and **Local CUPS**.
* Left column: compact color-coded toner/ink bars (automatically adapts to monochrome or CMYK printers) and **Maintenance Units (SNMP RFC 3805)** in a 2-column grid (drums, belt unit, fuser, waste toner box).
* Right column: **Pages printed** KPI card (with serial number), **Paper trays** status card, and the active **CUPS print queue** with per-job cancellation and an optional recent history toggle. SNMP sections stay silently hidden on USB printers or networks without SNMP.

### 2. Print (2-Column Workspace + Pinned Print Bar)
* Left column: visual **Drag & Drop** dropzone and scrollable file queue with PDF icons and image thumbnails (also supports **Add Files** and **Open With**).
* Right column: **Essential Settings** with 1-click segmented toggles (Copies, Page range, Color / B&W, 1-sided / Book / Flip, Paper size) plus a collapsible **Advanced Options** drawer (Paper type, dynamic Paper tray when >1 tray is supported, **N-up** `1`/`2`/`4`, Scaling, Orientation) with a live summary subtitle.
* Bottom bar (always visible): live settings summary and the **Print** button.

### 3. Scan & Photocopy (2-Column Workspace + Guided 2-Sided + `< 2 MB` PDF)
* Automatically prefers **stable direct AirScan / eSCL TCP URIs** (`airscan:escl:<Name>:http://<IP>:80/eSCL/`) over ephemeral `e0`/`w1` indices, with automatic stale-device recovery — plus full support for Brother official SANE drivers (`brscan3`, `brscan4`, `brscan5`) over network or USB.
* Left column: full-width device & **Quick Profile** selector (with inline refresh, save, and delete icons), 1-click segmented toggles (**Flatbed / ADF / 2-sided**, **Color / Gray / B&W**, **100 / 200 / 300 / 600 DPI**), Page size, collapsible **Adjustments & OCR** (Brightness, Contrast, Searchable PDF OCR), and a **pinned Scan / Cancel button** at the bottom.
* **Guided Manual 2-Sided ADF (`2-sided`)**: scans front pages (`1, 3, 5…`), opens a guided step 2 dialog to flip the stack (with automatic reverse-order toggle for standard Brother ADF feeders), scans the backs, and interleaves every page in order (`1, 2, 3, 4, 5, 6`). If step 2 is cancelled or fails, your front pages are kept safely.
* Right column: preview toolbar with **Zoom** (`-` / `Fit` / `+`), reversible **Clean** document filter (whitens dull backgrounds & sharpens text), **Crop**, ±90° rotation, **Copy to clipboard (`Ctrl+C`)**, page deletion, a **horizontal multi-page thumbnail strip** with `[< | >]` reorder buttons, and a **pinned Export footer** (**Photocopy**, **PNG / JPEG**, **Save as PDF**).
* **PDF Size & Quality Dialog**: choose **Balanced (recommended)**, **Compact / Email (`< 2 MB` adaptive compression)**, or **Original quality** (plus optional OCR). After saving, the confirmation toast displays the final file size and an **Open folder** button.
* **Photocopy**: opens a dialog to choose copies, color/grayscale, two-sided printing, or **ID Card layout** (combines the first 2 scanned pages onto a single A4 page).

### 4. Settings (2-Column Layout + Appearance + MCP Snippet)
* Left column: choose **Automatic** discovery or set a specific CUPS printer, fixed IP address, or default scanner; switch **Appearance** (`Auto` / `Light` / `Dark`) immediately, switch **Interface language** (`Auto`, English, Français, Español, Deutsch) without restarting, configure auto-refresh, **Desktop notifications**, and default scan folder.
* Right column: live **System Diagnostics** verifying CUPS, IPP Tool, SANE, AirScan, Brother drivers, optional OCR, and a one-click **Copy JSON** button for the built-in **[MCP Server](MCP-Server)**.
* Bottom bar: **Re-run network discovery** and **Save Settings**.

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+1` … `Ctrl+4` | Switch between Dashboard, Print, Scan, and Settings tabs |
| `Ctrl+R` / `F5` | Refresh live printer status and queue |
| `Ctrl+Enter` | Start scanning (on the Scan tab) |
| `Ctrl+P` | Print queued files (Print tab) or open Photocopy dialog (Scan tab) |
| `Ctrl+S` | Open Save as PDF dialog (Scan tab) or Save Settings (Settings tab) |
| `Ctrl+C` | Copy current scanned page image to clipboard (Scan tab) |
| `Ctrl++` / `Ctrl+-` / `Ctrl+0` | Zoom in / Zoom out / Fit preview (Scan tab) |

---

## MCP Server CLI (`brother-center-mcp`)

See the dedicated **[MCP Server Wiki Guide](MCP-Server)** for setup and AI agent examples:

```bash
brother-center-mcp --print-config        # Print ready-to-paste client JSON
brother-center-mcp --read-only           # Start in read-only monitoring mode
brother-center-mcp --max-copies 5        # Lower the print copy safety cap
```

---

## Configuration File Path

User settings and custom scan profiles are stored in standard XDG JSON format:

```text
~/.config/brother-center/config.json
```

To reset all settings back to defaults:

```bash
rm -f ~/.config/brother-center/config.json
```
