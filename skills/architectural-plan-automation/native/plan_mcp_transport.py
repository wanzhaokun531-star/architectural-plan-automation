"""MCP tools schema and HTTP/Stdio transport helpers extracted from cad_plan_mcp_server."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
from typing import Any


def _mcp():
    import __main__ as m
    if hasattr(m, "handle_jsonrpc") and hasattr(m, "inspect_desktop_context"):
        return m
    import cad_plan_mcp_server
    return cad_plan_mcp_server


TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "cad_host_preflight",
        "description": "Inspect the MCP server's Windows WindowStation/Desktop context and verify desktopMatch and skill PowerShell entrypoints.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "cad_plan_intake",
        "description": "Run Invoke-PlanIntake.ps1 on a source DWG in an isolated background job with round input manifest reconciliation, frozen snapshot SHA-256 binding, unified 11-category checklist, and receipt-driven outputs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_dwg": {"type": "string"},
                "work_directory": {"type": "string"},
                "job_manifest": {"type": "string"},
                "extra_inputs": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {"type": "string", "minLength": 1},
                            {
                                "type": "object",
                                "properties": {
                                    "path": {"type": "string", "minLength": 1},
                                    "inputId": {"type": ["string", "null"]},
                                    "role": {
                                        "type": "string",
                                        "enum": ["companion", "annotation", "baseline"],
                                        "default": "companion",
                                    },
                                    "materialRound": {"type": ["integer", "null"]},
                                    "reviewStatus": {
                                        "type": "string",
                                        "enum": ["reviewed_full", "reviewed_partial", "unreviewed", "unreadable"],
                                        "default": "unreviewed",
                                    },
                                    "reviewedScope": {"type": ["string", "null"]},
                                    "unreviewedScope": {"type": ["string", "null"]},
                                    "reviewEvidence": {"type": ["string", "null"]},
                                    "snapshotSHA256": {
                                        "type": ["string", "null"],
                                        "pattern": "^[0-9A-Fa-f]{64}$",
                                    },
                                    "reason": {"type": ["string", "null"]},
                                },
                                "required": ["path"],
                                "additionalProperties": False,
                            },
                        ]
                    },
                    "default": [],
                },
                "review_records": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "inputId": {"type": ["string", "null"]},
                            "path": {"type": ["string", "null"]},
                            "reviewStatus": {
                                "type": "string",
                                "enum": ["reviewed_full", "reviewed_partial", "unreviewed", "unreadable"],
                            },
                            "reviewedScope": {"type": ["string", "null"]},
                            "unreviewedScope": {"type": ["string", "null"]},
                            "reviewEvidence": {"type": ["string", "null"]},
                            "snapshotSHA256": {
                                "type": ["string", "null"],
                                "pattern": "^[0-9A-Fa-f]{64}$",
                            },
                            "reason": {"type": ["string", "null"]},
                        },
                        "required": ["reviewStatus"],
                        "additionalProperties": False,
                    },
                    "default": [],
                },
                "unread_scope": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                },
                "retry_failed": {"type": "boolean", "default": False},
                "request_id": {"type": "string"},
                "wait_seconds": {"type": "number", "default": 25},
                "timeout_seconds": {"type": "number"},
            },
            "required": ["source_dwg", "work_directory"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cad_plan_draw_and_publish",
        "description": "Run AutoCAD/TArch drawing generation with -Stage candidate (no duplicate final review), derive stair handles without mutating frozen review-basis.json, and when stage=='publish' run Invoke-PlanReview.ps1 -Final + atomic 3-state publish.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {"type": "string"},
                "source_dwg": {"type": "string"},
                "plan_spec": {"type": "string"},
                "review_basis": {"type": "string"},
                "ac_model": {"type": "string"},
                "stage": {"type": "string", "enum": ["candidate", "publish"], "default": "publish"},
                "output_name": {"type": "string"},
                "pending_authorization": {"type": ["object", "string"]},
                "request_id": {"type": "string"},
                "wait_seconds": {"type": "number", "default": 25},
                "timeout_seconds": {"type": "number"},
            },
            "required": ["project_root", "source_dwg", "plan_spec", "review_basis"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cad_plan_assemble_spec",
        "description": "Synchronously assemble plan.json, review-basis.json, and SHA-bound p0-evidence.json from compact project-decisions and intake drafts (no CAD launched).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_dwg": {"type": "string"},
                "intake_dir": {"type": "string"},
                "decisions": {"type": ["object", "string"]},
                "output_dir": {"type": "string"},
                "strict": {"type": "boolean", "default": True},
                "request_id": {"type": "string"},
            },
            "required": ["source_dwg", "intake_dir", "decisions", "output_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cad_plan_indoor_ac",
        "description": "Run Invoke-PlanIndoorAC.ps1 on an existing plan DWG for standalone indoor AC placement/hole revision (acOnly).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drawing_dwg": {"type": "string"},
                "review_basis": {"type": "string"},
                "output_dwg": {"type": "string"},
                "work_directory": {"type": "string"},
                "request_id": {"type": "string"},
                "wait_seconds": {"type": "number", "default": 25},
                "timeout_seconds": {"type": "number"},
            },
            "required": ["drawing_dwg", "review_basis", "output_dwg", "work_directory"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cad_plan_local_repair",
        "description": "Run Invoke-PlanLocalRepair.ps1 (with optional -PlotCheck) on an existing candidate DWG for fast in-place annotation adjustments before formal Invoke-PlanReview.ps1 -Final.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_dwg": {"type": "string"},
                "drawing_dwg": {"type": "string"},
                "repair_spec": {"type": "string"},
                "output_dwg": {"type": "string"},
                "work_directory": {"type": "string"},
                "review_basis": {"type": "string"},
                "layouts": {"type": "array", "items": {"type": "string"}},
                "plot_check": {"type": "boolean", "default": False},
                "request_id": {"type": "string"},
                "wait_seconds": {"type": "number", "default": 25},
                "timeout_seconds": {"type": "number"},
            },
            "required": ["source_dwg", "drawing_dwg", "repair_spec", "output_dwg", "work_directory"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cad_plan_review_final",
        "description": "Run Invoke-PlanReview.ps1 on a DWG in a background job and return auditDir, separate jobStatus vs releaseState, and review.json summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_dwg": {"type": "string"},
                "drawing_dwg": {"type": "string"},
                "review_basis": {"type": "string"},
                "basis_directory": {"type": "string"},
                "work_directory": {"type": "string"},
                "publish_directory": {"type": "string", "description": "Fresh delivery directory for this existing candidate after full final review"},
                "pending_authorization": {"type": ["object", "string"]},
                "final": {"type": "boolean", "default": True},
                "request_id": {"type": "string"},
                "wait_seconds": {"type": "number", "default": 25},
                "timeout_seconds": {"type": "number"},
            },
            "required": ["source_dwg", "drawing_dwg", "review_basis", "work_directory"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cad_job_status",
        "description": "Wait up to wait_seconds and check separated jobStatus/releaseState and result of a background CAD MCP job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "wait_seconds": {"type": "number", "default": 25},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
]

def serve_stdio() -> int:
    """Serve newline-delimited MCP JSON-RPC over stdin/stdout."""
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer
    while True:
        raw = stdin_buf.readline()
        if not raw:
            break
        line = raw.decode("utf-8-sig", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
        else:
            resp = _mcp().handle_jsonrpc(msg)
        if resp is not None:
            encoded = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
            stdout_buf.write(encoded)
            stdout_buf.flush()
    return 0

class _StreamableHttpHandler(BaseHTTPRequestHandler):
    """Minimal Streamable HTTP handler for MCP (/mcp) and health check (/health)."""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[cad-mcp-http] {fmt % args}\n")
        sys.stderr.flush()

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            body = json.dumps({"status": "ok", **_mcp().inspect_desktop_context()}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _is_loopback_host(self, raw_host: str) -> bool:
        host = (raw_host or "").strip().lower()
        if not host:
            return False
        if host.startswith("["):
            host = host.split("]", 1)[0] + "]"
        else:
            host = host.split(":", 1)[0]
        return host in {"127.0.0.1", "localhost", "[::1]", "::1"}

    def _reject_http(self, status: int, message: str) -> None:
        err = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": message}}, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(err)))
        self.end_headers()
        self.wfile.write(err)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/mcp":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        host_hdr = self.headers.get("Host", "")
        if host_hdr and not self._is_loopback_host(host_hdr):
            self._reject_http(403, "Forbidden non-loopback Host header")
            return
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            from urllib.parse import urlparse
            parsed = urlparse(origin)
            if parsed.scheme not in ("http", "https") or not self._is_loopback_host(parsed.hostname or ""):
                self._reject_http(403, "Forbidden cross-origin request")
                return
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._reject_http(415, "Content-Type must be application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            self._reject_http(400, "Invalid Content-Length")
            return
        if length < 0:
            self._reject_http(400, "Missing or negative Content-Length")
            return
        if length > 10 * 1024 * 1024:
            self._reject_http(413, "Request payload exceeds 10 MiB limit")
            return
        raw = self.rfile.read(length)
        try:
            msg = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            err = json.dumps(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return

        resp = _mcp().handle_jsonrpc(msg)
        if resp is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        body = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

def serve_http(host: str, port: int) -> int:
    """Serve Streamable HTTP MCP endpoint at http://<host>:<port>/mcp."""
    server = ThreadingHTTPServer((host, port), _StreamableHttpHandler)
    sys.stderr.write(f"[cad-mcp-http] Listening on http://{host}:{port}/mcp\n")
    sys.stderr.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
