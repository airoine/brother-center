# MCP Server — Control Your Printer & Scanner from AI Agents

Brother Center includes a built-in **Model Context Protocol (MCP)** server: **`brother-center-mcp`**.

* **100% local `stdio` transport** (JSON-RPC 2.0) — zero open network ports, zero telemetry, zero extra Python packages required.
* **Headless-friendly** — does not require GTK or a graphical display session.
* **Installed automatically** in `/usr/bin/brother-center-mcp` by both the `.deb` (Ubuntu/Debian) and `.rpm` (Fedora) packages.

---

## Real-World Examples (What Can You Do With It?)

Once connected to an AI assistant (Antigravity, Claude Desktop, Cursor, Gemini CLI, etc.), you can combine Brother Center with your other tools (filesystem, Gmail, PDF readers) using plain natural language:

1. **Scan, read, and auto-file paper documents**
   > *"Scan the document on my Brother scanner as a compact `< 2 MB` PDF with the Clean Document filter, read the supplier name and date, and rename it to `2026-12-29_Electricity_Bill.pdf` in `~/Documents/Bills`."*
2. **Print directly from Gmail or local folders**
   > *"Print the last email I received from Amazon on my Brother printer."*
   > *"Print pages 1 to 4 of `~/Documents/contract.pdf` in grayscale, two-sided (long edge)."*
3. **Check ink/toner health & page counters**
   > *"Check my Brother printer status, toner levels, and total pages printed."*
4. **Multi-page ADF batch scanning**
   > *"Scan all pages in the ADF feeder at 200 DPI grayscale into a searchable OCR PDF at `~/Documents/notes.pdf`."*
5. **Queue control & troubleshooting**
   > *"Show my active CUPS print jobs and cancel any stuck job."*
   > *"Pause my printer until I refill tray 1."*

---

## Configuration in MCP Clients

You can copy the exact JSON snippet from the GUI (**Settings → System Diagnostics → MCP Server → Copy JSON**) or print it in a terminal:

```bash
brother-center-mcp --print-config
# Or read-only mode:
brother-center-mcp --read-only --print-config
```

### Standard Configuration (Full Access with Safety Caps)
```json
{
  "mcpServers": {
    "brother-center": {
      "command": "brother-center-mcp",
      "args": []
    }
  }
}
```

### Read-Only Configuration (Monitoring Only)
```json
{
  "mcpServers": {
    "brother-center": {
      "command": "brother-center-mcp",
      "args": ["--read-only"]
    }
  }
}
```

### Where to Paste the Config

| Client | Configuration File / Location |
| :--- | :--- |
| **Antigravity** | `~/.gemini/config/mcp_config.json` (inspect active tools in **Additional Options `...` → MCP Servers**) |
| **Claude Desktop (Linux)** | `~/.config/Claude/claude_desktop_config.json` |
| **Cursor** | `~/.cursor/mcp.json` or `.cursor/mcp.json` |
| **Gemini CLI** | `~/.gemini/settings.json` |
| **Running from source** | Replace `"command": "brother-center-mcp"` with `"/path/to/brother-center/bin/brother-center-mcp"` |

---

## CLI Options & Safety Guardrails

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--read-only` | `off` | Hides **and** server-side blocks all physical/write tools (`print_file`, `scan_document`, `cancel_print_job`, `set_printer_paused`). |
| `--max-copies N` | `10` | Hard upper limit on `copies` per `print_file` call (`1..99`) to prevent accidental bulk printing. |
| `--lang CODE` | `en` | Language for status labels (`en`, `fr`, `es`, `de`, `auto`). |
| `--print-config` | — | Prints a ready-to-paste MCP client JSON snippet and exits. |
| `--version` | — | Prints `brother-center-mcp <version>`. |

Both `print_file` and `scan_document` also support **`dry_run: true`**, which validates file paths, scanner/printer availability, and CUPS options without consuming paper or activating the scanner.

---

## Available MCP Tools (10 Total)

### Read-Only Tools (6 — always available, `readOnlyHint: true`)

| Tool | Description |
| :--- | :--- |
| `list_printers` | List installed CUPS printers (Brother sorted first) and configured default. |
| `list_scanners` | List available SANE / direct AirScan eSCL / Brother (`brscan3/4/5`) scanners. |
| `get_printer_status` | Live IPP printer state (with CUPS fallback), LCD message, alerts, uptime, toner/ink levels, and paper trays. |
| `get_maintenance_info` | RFC 3805 SNMP Printer-MIB counters (total printed pages, serial number, drums, belt, fuser, waste toner box). |
| `get_printer_capabilities` | Inspect hardware support for color, duplex modes, and input paper trays. |
| `list_print_jobs` | List active CUPS print jobs (optional `include_completed: true` for recent history). |

### Physical / Write Tools (4 — disabled under `--read-only`)

| Tool | Key Parameters | Description |
| :--- | :--- | :--- |
| `print_file` | `file_path`, `copies`, `color_mode`, `sides`, `media` (`A4`, `Letter`…), `page_ranges`, `number_up` (`1`/`2`/`4`), `dry_run` | Submit a local PDF, PNG, JPEG, or text file to CUPS (enforces `--max-copies`). |
| `scan_document` | `output_path`, `output_format` (`pdf`/`png`/`jpeg`), `pdf_preset` (`balanced`/`compact`/`original`), `max_size_mb`, `source` (`flatbed`/`adf`), `mode` (`color`/`gray`/`bw`), `dpi`, `clean_document`, `enable_ocr`, `dry_run` | Scan one page or an ADF batch using direct AirScan/eSCL URIs (with stale-device auto-recovery) and return the saved file path(s) and size. |
| `cancel_print_job` | `job_id` | Cancel an active CUPS print job. |
| `set_printer_paused` | `paused` (`true`/`false`), `printer_name` | Pause or resume a CUPS print queue. |

---

## Quick Verification from Terminal

You can test the MCP server directly over `stdio` without printing or scanning anything:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_printer_status","arguments":{}}}' \
  | brother-center-mcp --read-only
```
