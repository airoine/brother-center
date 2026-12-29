"""Brother Center MCP Server (Model Context Protocol over stdio, JSON-RPC 2.0).

Pure Python standard library implementation (zero external dependencies) that lets
AI agents inspect and safely control Brother printers and scanners via CUPS, IPP,
SNMP RFC 3805, and SANE / direct AirScan eSCL.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Optional, TextIO

from brother_center import __version__
from brother_center.config import load_config
from brother_center.discovery import (
    DiscoveredScanner,
    discover_printer_ip,
    list_cups_printers,
    list_scanners,
    pick_default_printer,
    pick_fallback_scanner,
)
from brother_center.i18n import init_language
from brother_center.ipp_client import get_printer_status
from brother_center.printer import (
    PrintOptions,
    build_cups_options,
    cancel_job,
    get_printer_capabilities,
    list_jobs,
    pause_printer,
    print_file,
    resume_printer,
)
from brother_center.scanner import (
    PAGE_FORMATS_MM,
    ScanOptions,
    ScannerController,
    export_pages_images,
    export_pages_pdf,
    format_file_size,
    ocr_backend_available,
    toggle_clean_document,
)
from brother_center.snmp_client import query_snmp_maintenance


SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

MEDIA_ALIASES: dict[str, str] = {
    "a4": "iso_a4_210x297mm",
    "a5": "iso_a5_148x210mm",
    "a6": "iso_a6_105x148mm",
    "letter": "na_letter_8.5x11in",
    "dl": "iso_dl_110x220mm",
    "c5": "iso_c5_162x229mm",
}


def mcp_client_config_snippet(command: str = "brother-center-mcp", read_only: bool = False) -> str:
    """Return a ready-to-paste JSON MCP client configuration snippet."""
    entry: dict[str, Any] = {"command": command}
    if read_only:
        entry["args"] = ["--read-only"]
    return json.dumps({"mcpServers": {"brother-center": entry}}, indent=2)


class BrotherMcpServer:
    """Stateful-free MCP tool dispatcher with read-only and copy-limit guardrails."""

    def __init__(self, read_only: bool = False, max_copies: int = 10) -> None:
        self.read_only = bool(read_only)
        self.max_copies = max(1, min(99, int(max_copies)))
        self._tool_specs: list[dict[str, Any]] = self._build_tool_specs()
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "list_printers": self._tool_list_printers,
            "list_scanners": self._tool_list_scanners,
            "get_printer_status": self._tool_get_printer_status,
            "get_maintenance_info": self._tool_get_maintenance_info,
            "get_printer_capabilities": self._tool_get_printer_capabilities,
            "list_print_jobs": self._tool_list_print_jobs,
            "print_file": self._tool_print_file,
            "scan_document": self._tool_scan_document,
            "cancel_print_job": self._tool_cancel_print_job,
            "set_printer_paused": self._tool_set_printer_paused,
        }
        self._write_tools: set[str] = {
            "print_file",
            "scan_document",
            "cancel_print_job",
            "set_printer_paused",
        }

    # ------------------------------------------------------------------
    # Tool definitions (JSON Schema + MCP annotations)
    # ------------------------------------------------------------------
    def _build_tool_specs(self) -> list[dict[str, Any]]:
        ro_ann = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
        write_ann = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
        destr_ann = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False}

        return [
            {
                "name": "list_printers",
                "description": "List CUPS printers installed on this Linux machine (Brother printers sorted first).",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                "annotations": ro_ann,
            },
            {
                "name": "list_scanners",
                "description": "List available SANE / AirScan eSCL / Brother scanners with stable direct URIs.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "use_full_probe": {
                            "type": "boolean",
                            "description": "Run full discovery (airscan-discover + scanimage -L). Default true.",
                            "default": True,
                        },
                        "printer_ip": {
                            "type": "string",
                            "description": "Optional printer IPv4 hint for direct TCP eSCL probing.",
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": ro_ann,
            },
            {
                "name": "get_printer_status",
                "description": "Get live printer status, LCD message, alerts, uptime, toner/ink levels, and paper trays via IPP (with CUPS fallback).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "printer_name": {
                            "type": "string",
                            "description": "Optional CUPS printer name (auto-detects default Brother printer if omitted).",
                        },
                        "printer_ip": {
                            "type": "string",
                            "description": "Optional printer IPv4 address (auto-detected if omitted).",
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": ro_ann,
            },
            {
                "name": "get_maintenance_info",
                "description": "Query RFC 3805 SNMP Printer-MIB counters (total pages printed, serial number, drum/belt/fuser/waste-box health).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "printer_ip": {
                            "type": "string",
                            "description": "Optional printer IPv4 address (auto-detected if omitted).",
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": ro_ann,
            },
            {
                "name": "get_printer_capabilities",
                "description": "Inspect CUPS hardware capabilities (color support, duplex support, paper trays).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "printer_name": {
                            "type": "string",
                            "description": "Optional CUPS printer name (auto-detects default Brother printer if omitted).",
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": ro_ann,
            },
            {
                "name": "list_print_jobs",
                "description": "List active CUPS print jobs (and optionally recent completed jobs).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "printer_name": {
                            "type": "string",
                            "description": "Optional CUPS printer name (auto-detects default Brother printer if omitted).",
                        },
                        "include_completed": {
                            "type": "boolean",
                            "description": "Include recently completed jobs. Default false.",
                            "default": False,
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": ro_ann,
            },
            {
                "name": "print_file",
                "description": (
                    f"Print a local document (PDF, PNG, JPEG, plain text) via CUPS. "
                    f"Capped at {self.max_copies} copies per call for safety; supports dry_run validation."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["file_path"],
                    "properties": {
                        "file_path": {"type": "string", "description": "Path to the local file to print."},
                        "printer_name": {"type": "string", "description": "Optional CUPS printer name."},
                        "copies": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": self.max_copies,
                            "default": 1,
                            "description": f"Number of copies (1..{self.max_copies}).",
                        },
                        "page_ranges": {"type": "string", "description": "Optional page range, e.g. '1-3, 5'."},
                        "color_mode": {
                            "type": "string",
                            "enum": ["color", "monochrome"],
                            "default": "color",
                        },
                        "sides": {
                            "type": "string",
                            "enum": ["one-sided", "two-sided-long-edge", "two-sided-short-edge"],
                            "default": "one-sided",
                        },
                        "media": {
                            "type": "string",
                            "default": "A4",
                            "description": "Paper size: A4, A5, A6, Letter, DL, C5, or raw IPP media name.",
                        },
                        "media_type": {"type": "string", "default": "Stationery"},
                        "media_source": {"type": "string", "default": "auto", "description": "Tray: auto, main, manual..."},
                        "number_up": {"type": "integer", "enum": [1, 2, 4], "default": 1},
                        "scaling": {"type": "string", "enum": ["auto", "fit", "fill", "none"], "default": "auto"},
                        "orientation": {"type": "string", "enum": ["portrait", "landscape"], "default": "portrait"},
                        "title": {"type": "string", "description": "Optional CUPS job title."},
                        "dry_run": {
                            "type": "boolean",
                            "default": False,
                            "description": "If true, validate inputs and return CUPS options without printing.",
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": write_ann,
            },
            {
                "name": "scan_document",
                "description": (
                    "Scan one page (flatbed) or multiple pages (ADF) and export to PDF (Balanced, Compact < 2 MB, or Original), "
                    "PNG, or JPEG. Optionally applies the Clean Document filter and OCR, then returns the saved file path(s)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "output_path": {
                            "type": "string",
                            "description": "Optional destination path (defaults to Brother Center's default save folder).",
                        },
                        "output_format": {
                            "type": "string",
                            "enum": ["pdf", "png", "jpeg"],
                            "default": "pdf",
                        },
                        "pdf_preset": {
                            "type": "string",
                            "enum": ["balanced", "compact", "original"],
                            "default": "balanced",
                            "description": "'compact' automatically compresses to stay under max_size_mb (default 2 MB).",
                        },
                        "max_size_mb": {
                            "type": "number",
                            "minimum": 0.25,
                            "maximum": 50.0,
                            "default": 2.0,
                            "description": "Target maximum PDF size in MB when pdf_preset='compact'.",
                        },
                        "enable_ocr": {
                            "type": "boolean",
                            "default": False,
                            "description": "Embed searchable OCR text layer in PDF if ocrmypdf or tesseract is installed.",
                        },
                        "source": {
                            "type": "string",
                            "enum": ["flatbed", "adf"],
                            "default": "flatbed",
                        },
                        "mode": {
                            "type": "string",
                            "enum": ["color", "gray", "bw"],
                            "default": "color",
                        },
                        "dpi": {
                            "type": "integer",
                            "enum": [100, 200, 300, 600],
                            "default": 300,
                        },
                        "page_format": {
                            "type": "string",
                            "enum": ["A4", "A5", "Letter", "Complet"],
                            "default": "A4",
                        },
                        "clean_document": {
                            "type": "boolean",
                            "default": False,
                            "description": "Apply Clean Document filter (whiten dull paper background & sharpen text).",
                        },
                        "scanner_device": {
                            "type": "string",
                            "description": "Optional SANE device URI (auto-selects best direct AirScan/eSCL scanner if omitted).",
                        },
                        "dry_run": {
                            "type": "boolean",
                            "default": False,
                            "description": "If true, verify scanner and output path without starting a physical scan.",
                        },
                    },
                    "additionalProperties": False,
                },
                "annotations": write_ann,
            },
            {
                "name": "cancel_print_job",
                "description": "Cancel an active CUPS print job by its numeric job_id.",
                "inputSchema": {
                    "type": "object",
                    "required": ["job_id"],
                    "properties": {
                        "job_id": {"type": "integer", "minimum": 1, "description": "CUPS print job ID to cancel."},
                    },
                    "additionalProperties": False,
                },
                "annotations": destr_ann,
            },
            {
                "name": "set_printer_paused",
                "description": "Pause or resume a CUPS printer queue.",
                "inputSchema": {
                    "type": "object",
                    "required": ["paused"],
                    "properties": {
                        "paused": {"type": "boolean", "description": "True to pause printer, false to resume."},
                        "printer_name": {"type": "string", "description": "Optional CUPS printer name."},
                    },
                    "additionalProperties": False,
                },
                "annotations": write_ann,
            },
        ]

    def visible_tools(self) -> list[dict[str, Any]]:
        if self.read_only:
            return [t for t in self._tool_specs if t["name"] not in self._write_tools]
        return list(self._tool_specs)

    # ------------------------------------------------------------------
    # Resolution helpers
    # ------------------------------------------------------------------
    def _resolve_printer(self, args: dict[str, Any]) -> tuple[str, Optional[str]]:
        cfg = load_config()
        pref_printer = str(args.get("printer_name") or cfg.get("printer_name") or "").strip()
        pref_ip = str(args.get("printer_ip") or cfg.get("printer_ip") or "").strip()
        selected = pick_default_printer(pref_printer)
        printer_name = selected.name if selected else pref_printer
        uri = selected.device_uri if selected else ""
        ip = discover_printer_ip(preferred_ip=pref_ip, device_uri=uri)
        return printer_name, ip

    def _resolve_scanner(self, args: dict[str, Any]) -> tuple[DiscoveredScanner, Optional[str]]:
        cfg = load_config()
        _pname, ip = self._resolve_printer(args)
        requested = str(args.get("scanner_device") or cfg.get("scanner_device") or "").strip()

        if requested:
            # Infer backend from URI prefix
            backend = "other"
            if requested.startswith("airscan:wsd:") or requested.startswith("airscan:w"):
                backend = "airscan_wsd"
            elif requested.startswith("airscan:"):
                backend = "airscan"
            elif requested.startswith("escl:"):
                backend = "escl"
            else:
                for pfx in ("brother5", "brother4", "brother3"):
                    if requested.startswith(f"{pfx}:"):
                        backend = pfx
                        break
            return DiscoveredScanner(device=requested, label=requested, backend=backend, ip=ip), ip

        scanners = list_scanners(use_full_probe=True, printer_ip=ip)
        if not scanners:
            raise RuntimeError("No scanner detected on the local network or USB.")
        return scanners[0], ip

    # ------------------------------------------------------------------
    # Tool handlers
    # ------------------------------------------------------------------
    def _tool_list_printers(self, _args: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config()
        printers = list_cups_printers()
        return {
            "configured_default": str(cfg.get("printer_name", "")),
            "printers": [asdict(p) for p in printers],
        }

    def _tool_list_scanners(self, args: dict[str, Any]) -> dict[str, Any]:
        use_full = bool(args.get("use_full_probe", True))
        ip_hint = str(args.get("printer_ip") or "").strip() or None
        if ip_hint is None:
            _pname, ip_hint = self._resolve_printer(args)
        scanners = list_scanners(use_full_probe=use_full, printer_ip=ip_hint)
        return {
            "printer_ip_hint": ip_hint,
            "scanners": [asdict(s) for s in scanners],
        }

    def _tool_get_printer_status(self, args: dict[str, Any]) -> dict[str, Any]:
        printer_name, ip = self._resolve_printer(args)
        status = get_printer_status(printer_name, ip=ip)
        return {
            "online": status.online,
            "source": status.source,
            "printer_name": status.printer_name,
            "model": status.model,
            "ip": status.ip,
            "state": status.state,
            "state_label": status.state_label,
            "state_reasons": list(status.state_reasons),
            "lcd_message": status.lcd_message,
            "uptime_seconds": status.uptime_seconds,
            "web_url": status.web_url,
            "toners": [
                {
                    "code": t.code,
                    "label": t.label,
                    "level": t.level,
                    "low_level": t.low_level,
                    "is_low": t.is_low,
                    "supply_type": t.supply_type,
                }
                for t in status.toners
            ],
            "input_trays": [asdict(tr_info) for tr_info in status.input_trays],
            "error": status.error,
        }

    def _tool_get_maintenance_info(self, args: dict[str, Any]) -> dict[str, Any]:
        _printer_name, ip = self._resolve_printer(args)
        snmp = query_snmp_maintenance(ip)
        return {
            "ip": ip,
            "available": snmp.available,
            "total_pages": snmp.total_pages,
            "serial_number": snmp.serial_number,
            "supplies": [asdict(item) for item in snmp.supplies],
        }

    def _tool_get_printer_capabilities(self, args: dict[str, Any]) -> dict[str, Any]:
        printer_name, _ip = self._resolve_printer(args)
        caps = get_printer_capabilities(printer_name)
        return {
            "printer_name": printer_name,
            **asdict(caps),
        }

    def _tool_list_print_jobs(self, args: dict[str, Any]) -> dict[str, Any]:
        printer_name, _ip = self._resolve_printer(args)
        include_completed = bool(args.get("include_completed", False))
        jobs = list_jobs(printer_name, include_completed=include_completed)
        return {
            "printer_name": printer_name,
            "include_completed": include_completed,
            "jobs": [asdict(j) for j in jobs],
        }

    def _tool_print_file(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(args.get("file_path") or "").strip()
        if not raw_path:
            raise ValueError("file_path is required.")
        path = Path(raw_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        copies = int(args.get("copies", 1))
        if copies < 1 or copies > self.max_copies:
            raise ValueError(
                f"copies must be between 1 and {self.max_copies} (safety limit; override with --max-copies)."
            )

        color_mode = str(args.get("color_mode", "color"))
        if color_mode not in ("color", "monochrome"):
            raise ValueError("color_mode must be 'color' or 'monochrome'.")

        sides = str(args.get("sides", "one-sided"))
        if sides not in ("one-sided", "two-sided-long-edge", "two-sided-short-edge"):
            raise ValueError("Invalid sides value.")

        number_up = int(args.get("number_up", 1))
        if number_up not in (1, 2, 4):
            raise ValueError("number_up must be 1, 2, or 4.")

        scaling = str(args.get("scaling", "auto"))
        if scaling not in ("auto", "fit", "fill", "none"):
            raise ValueError("Invalid scaling value.")

        orientation = str(args.get("orientation", "portrait"))
        if orientation not in ("portrait", "landscape"):
            raise ValueError("orientation must be 'portrait' or 'landscape'.")

        raw_media = str(args.get("media", "A4")).strip()
        media = MEDIA_ALIASES.get(raw_media.lower(), raw_media)

        printer_name, _ip = self._resolve_printer(args)
        if not printer_name:
            raise RuntimeError("No CUPS printer detected.")

        opts = PrintOptions(
            copies=copies,
            page_ranges=str(args.get("page_ranges", "") or "").strip(),
            color_mode=color_mode,
            sides=sides,
            media=media,
            media_type=str(args.get("media_type", "Stationery") or "Stationery"),
            media_source=str(args.get("media_source", "auto") or "auto"),
            number_up=number_up,
            scaling=scaling,
            orientation=orientation,
        )
        cups_opts = build_cups_options(opts)

        if bool(args.get("dry_run", False)):
            return {
                "dry_run": True,
                "printed": False,
                "printer": printer_name,
                "file": str(path),
                "size_bytes": path.stat().st_size,
                "cups_options": cups_opts,
            }

        title = str(args.get("title") or "").strip() or None
        job_id = print_file(printer_name, str(path), opts, title=title)
        return {
            "printed": True,
            "job_id": job_id,
            "printer": printer_name,
            "file": str(path),
            "cups_options": cups_opts,
        }

    def _tool_scan_document(self, args: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config()
        output_format = str(args.get("output_format", "pdf")).lower()
        if output_format not in ("pdf", "png", "jpeg"):
            raise ValueError("output_format must be 'pdf', 'png', or 'jpeg'.")

        pdf_preset = str(args.get("pdf_preset", "balanced")).lower()
        if pdf_preset not in ("balanced", "compact", "original"):
            raise ValueError("pdf_preset must be 'balanced', 'compact', or 'original'.")

        max_size_mb = float(args.get("max_size_mb", 2.0))
        if not (0.25 <= max_size_mb <= 50.0):
            raise ValueError("max_size_mb must be between 0.25 and 50.0.")

        source = str(args.get("source", "flatbed")).lower()
        if source not in ("flatbed", "adf"):
            raise ValueError("source must be 'flatbed' or 'adf'.")

        mode = str(args.get("mode", "color")).lower()
        if mode not in ("color", "gray", "bw"):
            raise ValueError("mode must be 'color', 'gray', or 'bw'.")

        dpi = int(args.get("dpi", 300))
        if dpi not in (100, 200, 300, 600):
            raise ValueError("dpi must be 100, 200, 300, or 600.")

        page_format = str(args.get("page_format", "A4"))
        if page_format not in PAGE_FORMATS_MM:
            raise ValueError(f"page_format must be one of {sorted(PAGE_FORMATS_MM)}.")

        enable_ocr = bool(args.get("enable_ocr", False))
        clean_doc = bool(args.get("clean_document", False))
        dry_run = bool(args.get("dry_run", False))

        ext = {"pdf": ".pdf", "png": ".png", "jpeg": ".jpg"}[output_format]
        raw_out = str(args.get("output_path") or "").strip()
        if raw_out:
            dest = Path(raw_out).expanduser().resolve()
            if output_format == "pdf" and dest.suffix.lower() != ".pdf":
                dest = dest.with_suffix(".pdf")
        else:
            save_dir = Path(str(cfg.get("default_save_dir") or (Path.home() / "Documents"))).expanduser()
            stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            dest = save_dir / f"scan_{stamp}{ext}"

        scanner, ip_hint = self._resolve_scanner(args)

        if dry_run:
            return {
                "dry_run": True,
                "scanned": False,
                "scanner": asdict(scanner),
                "output_path": str(dest),
                "output_format": output_format,
                "pdf_preset": pdf_preset if output_format == "pdf" else None,
                "source": source,
                "mode": mode,
                "dpi": dpi,
                "page_format": page_format,
                "clean_document": clean_doc,
                "ocr_available": ocr_backend_available(),
            }

        dest.parent.mkdir(parents=True, exist_ok=True)
        ctrl = ScannerController()
        try:
            def resolve_fallback(failed_dev: str) -> Optional[tuple[str, str]]:
                fresh = list_scanners(use_full_probe=True, printer_ip=ip_hint)
                rep = pick_fallback_scanner(failed_dev, fresh)
                return (rep.device, rep.backend) if rep else None

            opts = ScanOptions(
                device=scanner.device,
                backend=scanner.backend,
                source=source,
                mode=mode,
                dpi=dpi,
                page_format=page_format,
            )
            pages = ctrl.scan(opts, resolve_fallback=resolve_fallback)
            if clean_doc:
                for page in pages:
                    toggle_clean_document(page)

            if output_format == "pdf":
                ocr_backend = ocr_backend_available() if enable_ocr else None
                out = export_pages_pdf(
                    pages,
                    dest,
                    enable_ocr=bool(ocr_backend),
                    ui_lang="en",
                    pdf_preset=pdf_preset,
                    max_size_mb=max_size_mb,
                )
                saved_files = [out]
            else:
                ocr_backend = None
                saved_files = export_pages_images(pages, dest, fmt=output_format.upper())

            total_bytes = sum(p.stat().st_size for p in saved_files if p.is_file())
            return {
                "scanned": True,
                "files": [str(p) for p in saved_files],
                "page_count": len(pages),
                "total_size_bytes": total_bytes,
                "total_size_human": format_file_size(total_bytes),
                "scanner": scanner.device,
                "output_format": output_format,
                "pdf_preset": pdf_preset if output_format == "pdf" else None,
                "clean_document": clean_doc,
                "ocr_backend_used": ocr_backend,
            }
        finally:
            ctrl.cleanup()

    def _tool_cancel_print_job(self, args: dict[str, Any]) -> dict[str, Any]:
        if "job_id" not in args:
            raise ValueError("job_id is required.")
        job_id = int(args["job_id"])
        if job_id < 1:
            raise ValueError("job_id must be a positive integer.")
        cancel_job(job_id)
        return {"cancelled": True, "job_id": job_id}

    def _tool_set_printer_paused(self, args: dict[str, Any]) -> dict[str, Any]:
        if "paused" not in args:
            raise ValueError("paused (boolean) is required.")
        paused = bool(args["paused"])
        printer_name, _ip = self._resolve_printer(args)
        if not printer_name:
            raise RuntimeError("No CUPS printer detected.")
        if paused:
            pause_printer(printer_name)
        else:
            resume_printer(printer_name)
        return {"printer_name": printer_name, "paused": paused}

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 / MCP request dispatch
    # ------------------------------------------------------------------
    def handle_message(self, msg: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Process one decoded JSON-RPC 2.0 message and return a response dict (or None for notifications)."""
        if not isinstance(msg, dict):
            return self._jsonrpc_error(None, -32600, "Invalid Request")

        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if not isinstance(method, str):
            return self._jsonrpc_error(req_id, -32600, "Invalid Request: missing method")

        # Notifications have no 'id' and must never receive a response
        if "id" not in msg:
            return None

        if method == "initialize":
            client_ver = str(params.get("protocolVersion") or "")
            proto = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            return self._jsonrpc_result(
                req_id,
                {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "brother-center", "version": __version__},
                    "instructions": (
                        "Brother Center MCP server for querying and controlling Brother printers and scanners on Linux. "
                        + ("Running in --read-only mode (physical print/scan actions are disabled)." if self.read_only else f"Safety cap: max {self.max_copies} copies per print_file call.")
                    ),
                },
            )

        if method == "ping":
            return self._jsonrpc_result(req_id, {})

        if method == "tools/list":
            return self._jsonrpc_result(req_id, {"tools": self.visible_tools()})

        if method == "tools/call":
            if not isinstance(params, dict):
                return self._jsonrpc_error(req_id, -32602, "Invalid params")
            tool_name = params.get("name")
            tool_args = params.get("arguments") or {}
            if not isinstance(tool_name, str) or tool_name not in self._handlers:
                return self._jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")
            if not isinstance(tool_args, dict):
                return self._jsonrpc_error(req_id, -32602, "Tool arguments must be a JSON object")
            if self.read_only and tool_name in self._write_tools:
                return self._jsonrpc_result(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": f"Tool '{tool_name}' is disabled because brother-center-mcp was started with --read-only.",
                            }
                        ],
                        "isError": True,
                    },
                )
            try:
                payload = self._handlers[tool_name](tool_args)
                return self._jsonrpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                )
            except Exception as exc:
                return self._jsonrpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"Error in {tool_name}: {exc}"}],
                        "isError": True,
                    },
                )

        if method in ("resources/list", "prompts/list"):
            key = "resources" if method.startswith("resources") else "prompts"
            return self._jsonrpc_result(req_id, {key: []})

        return self._jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def serve_stdio(
        self,
        in_stream: Optional[TextIO] = None,
        out_stream: Optional[TextIO] = None,
    ) -> int:
        """Run the newline-delimited JSON-RPC 2.0 loop until EOF."""
        reader = in_stream or sys.stdin
        writer = out_stream or sys.stdout

        for raw_line in reader:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = self._jsonrpc_error(None, -32700, f"Parse error: {exc}")
                writer.write(json.dumps(resp, ensure_ascii=False) + "\n")
                writer.flush()
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                writer.write(json.dumps(resp, ensure_ascii=False) + "\n")
                writer.flush()

        return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brother-center-mcp",
        description="Brother Center MCP server (stdio JSON-RPC 2.0) for AI agents on Linux.",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Expose only read-only monitoring/discovery tools (disable print, scan, and CUPS write actions).",
    )
    parser.add_argument(
        "--max-copies",
        type=int,
        default=10,
        help="Safety cap on copies per print_file call (1..99, default: 10).",
    )
    parser.add_argument(
        "--lang",
        default="en",
        help="Language for translated status labels (en, fr, es, de, auto; default: en).",
    )
    parser.add_argument(
        "--print-config",
        action="store_true",
        help="Print a ready-to-paste MCP client JSON configuration snippet and exit.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.print_config:
        sys.stdout.write(mcp_client_config_snippet(read_only=bool(args.read_only)) + "\n")
        return 0

    init_language(str(args.lang or "en"))
    server = BrotherMcpServer(read_only=bool(args.read_only), max_copies=int(args.max_copies))
    return server.serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
