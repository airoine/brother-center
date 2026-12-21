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

### 1. Dashboard
* Displays live printer status (Ready, Sleep, Printing, Paused), LCD screen message, and uptime via **direct IPP**.
* Shows color-coded toner or ink levels (adapts automatically to monochrome or CMYK printers).
* Shows **Counters & Maintenance (SNMP RFC 3805)** automatically when supported by the printer (total page counter, serial number, paper trays, drums, belt unit, fuser, waste toner box). Silently hidden on USB printers or networks without SNMP.
* Quick actions: **Refresh**, **Brother Web Interface**, **Test Page** (CMYK or monochrome), **Pause / Resume**, and **Local CUPS**.
* Displays the active **CUPS print queue** with per-job cancellation and an optional recent history toggle.

### 2. Print
* Add multiple files via **Add Files**, **Drag & Drop**, or **Open With**.
* Options adapt automatically to your printer's CUPS capabilities:
  * Copies & page ranges (e.g. `1-3, 5`)
  * Color / Grayscale (locked to Grayscale on monochrome printers)
  * Two-sided printing (disabled automatically on simplex-only models)
  * Paper size & media type
  * **Paper tray** (shown only if the printer declares more than one tray)
  * **Pages per sheet (N-up)**: `1`, `2`, or `4`
  * Scaling & orientation

### 3. Scan & Photocopy
* Supports **AirScan / eSCL** (driverless) as well as Brother official SANE drivers (`brscan3`, `brscan4`, `brscan5`) over network or USB.
* **Quick Profiles**: switch between saved presets or save your own custom profiles.
* **Multi-page workflow**: scan single pages from Flatbed or batches from the **ADF**, navigate between pages, reorder pages earlier/later, **Crop** interactively with the mouse, rotate ±90°, or delete pages.
* **Export**: save as multi-page **PDF** (with optional **Searchable PDF (OCR)** toggle when `ocrmypdf` or `tesseract` is installed), **PNG**, or **JPEG**.
* **Photocopy**: opens a dialog to choose copies, color/grayscale, two-sided printing, or **ID Card layout** (combines the first 2 scanned pages onto a single A4 page).

### 4. Settings
* Choose **Automatic** discovery or set a specific CUPS printer, fixed IP address, or default scanner.
* Switch the **Interface language** (`System default`, English, Français, Español, Deutsch) — applies immediately without restarting.
* Toggle **Desktop notifications** (low supply, paper jam, out of paper).
* Review **System Diagnostics** to verify CUPS, IPP Tool, SANE, AirScan, Brother drivers, and optional OCR availability.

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
