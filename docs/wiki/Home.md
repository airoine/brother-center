# Welcome to the Brother Center Wiki

**Brother Center** is an all-in-one native **GTK 4 / Libadwaita** desktop utility **and built-in MCP Server (`brother-center-mcp`)** for managing Brother network and USB multifunction printers on **Ubuntu**, **Debian**, and **Fedora (GNOME)**.

It uses standard Linux & network protocols (**CUPS**, **IPP Everywhere**, **SNMP RFC 3805**, **SANE**, and **AirScan / eSCL**) with dynamic hardware capability detection — features that a printer does not support are hidden automatically.

---

## Screenshots

*(All screenshots below use synthetic demo data — RFC 5737 documentation IP `192.0.2.46` and placeholder serial number.)*

### Dashboard — 2-Column Control Center (Light & Dark Mode)
![Dashboard](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/dashboard.png)

![Dashboard Dark Mode](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/dashboard-dark.png)

### Print — Dropzone, Segmented Controls & Pinned Footer
![Print](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/print.png)

### Scan — Direct AirScan/eSCL, Guided 2-Sided ADF, Clean Filter, `< 2 MB` PDF & Zoom
![Scan](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/scan.png)

### Settings, Appearance (Auto / Light / Dark), Diagnostics & MCP Config
![Settings](https://raw.githubusercontent.com/airoine/brother-center/main/docs/screenshots/settings.png)

---

## Wiki Contents

1. **[Installation](Installation)** — Install `.deb` (Ubuntu/Debian), `.rpm` (Fedora), optional OCR tools, or build from source.
2. **[MCP Server (AI Agents)](MCP-Server)** — Connect Brother Center (`brother-center-mcp`) to Antigravity, Claude Desktop, Cursor, or Gemini CLI with examples and safety guardrails.
3. **[Usage & CLI Commands](Usage-and-Commands)** — Launching from terminal or Files ("Open With"), guided 2-sided scanning, `< 2 MB` PDF export, keyboard shortcuts, and configuration paths.
4. **[Troubleshooting](Troubleshooting)** — Diagnostic commands for CUPS, IPP, SANE/AirScan, SNMP, firewalls, and desktop icons.
5. **[Translations & Development](Translations-and-Development)** — Contributing a new language JSON file, running unit tests, and building packages.
