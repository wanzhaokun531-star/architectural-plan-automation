"""Local whitelisted MCP server for architectural-plan-automation CAD workflows.

Supports Stdio transport (default) and Streamable HTTP transport (--http).
Zero third-party dependencies; runs strictly fixed PowerShell entrypoints
without arbitrary shell execution and without modifying the locked skill.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import traceback
from typing import Any
import uuid


def _resolve_skill_root() -> Path:
    """Resolve active skill root from PLAN_SKILL_ROOT or relative to this script inside <skill>/tools/."""
    env_root = os.environ.get("PLAN_SKILL_ROOT")
    if env_root and env_root.strip():
        return Path(env_root.strip()).resolve()
    here = Path(__file__).resolve()
    # Canonical home: <skill>/tools/cad_plan_mcp_server.py
    if (here.parents[1] / "tools" / "Invoke-PlanDraw.ps1").is_file():
        return here.parents[1]
    # Sandbox sibling fallback: <sandbox>/mcp/cad_plan_mcp_server.py -> <sandbox>/skill
    if (here.parents[1] / "skill" / "tools" / "Invoke-PlanDraw.ps1").is_file():
        return here.parents[1] / "skill"
    # Generic user home fallback without hardcoded username
    return Path.home() / ".codex" / "skills" / "architectural-plan-automation"


SKILL_ROOT = _resolve_skill_root()
_NATIVE_DIR = str((SKILL_ROOT / "native").resolve())
if _NATIVE_DIR not in sys.path:
    sys.path.insert(0, _NATIVE_DIR)

from plan_mcp_jobs import (  # type: ignore[import-not-found]
    BaseJobManager,
    PROCESS_QUERY_LIMITED_INFORMATION,
    STILL_ACTIVE,
    atomic_write_json as _atomic_write_json,
    compute_request_digest as _compute_request_digest,
    compute_request_digest_with_expected as _compute_request_digest_with_expected,
    file_digest_or_tag as _file_digest_or_tag,
    is_pid_alive as _is_pid_alive,
    sha256_file as _sha256_file,
    summarize_review as _summarize_review,
    verify_sealed_delivery_batch as _verify_sealed_delivery_batch,
)

INTAKE_SCRIPT = SKILL_ROOT / "tools" / "Invoke-PlanIntake.ps1"
DRAW_SCRIPT = SKILL_ROOT / "tools" / "Invoke-PlanDraw.ps1"
LOCAL_REPAIR_SCRIPT = SKILL_ROOT / "tools" / "Invoke-PlanLocalRepair.ps1"
INDOOR_AC_SCRIPT = SKILL_ROOT / "tools" / "Invoke-PlanIndoorAC.ps1"
REVIEW_SCRIPT = SKILL_ROOT / "tools" / "Invoke-PlanReview.ps1"


def _load_release_admission() -> Any:
    """Import the shared three-state release admission module from the active skill root."""
    native_dir = str((SKILL_ROOT / "native").resolve())
    if native_dir not in sys.path:
        sys.path.insert(0, native_dir)
    import plan_release_admission  # type: ignore[import-not-found]
    return plan_release_admission


SUPPORTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
DEFAULT_JOB_TIMEOUT_SECONDS = float(os.environ.get("CAD_PLAN_JOB_TIMEOUT_SECONDS") or "1800")


def _sha256_file(path: Path) -> str:
    """Compute uppercase SHA-256 hex digest for a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Atomically persist JSON to disk via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _unique_stamp() -> str:
    """Allocate a collision-free run stamp combining wall clock and random 8-hex suffix."""
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


def _clamp_wait_seconds(value: Any, default: float = 25.0) -> float:
    """Clamp wait_seconds into [0.0, 300.0]."""
    if value is None:
        return default
    try:
        sec = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(300.0, sec))


def _clamp_timeout_seconds(value: Any, default: float = DEFAULT_JOB_TIMEOUT_SECONDS) -> float:
    """Clamp outer job deadline timeout into [10.0, 7200.0]."""
    if value is None:
        return default
    try:
        sec = float(value)
    except (TypeError, ValueError):
        return default
    return max(10.0, min(7200.0, sec))


def _validate_dwg_path(raw: str, must_exist: bool = True) -> Path:
    """Validate a DWG file path."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Path must be a non-empty string")
    path = Path(raw.strip())
    if path.suffix.lower() != ".dwg":
        raise ValueError(f"Expected a .dwg file, got: {path.name}")
    if must_exist and not path.is_file():
        raise FileNotFoundError(f"DWG file not found: {path}")
    return path


def _default_output_name(source_dwg: Path | None = None) -> str:
    """Derive a project-agnostic default output filename from the source DWG stem."""
    if source_dwg is not None:
        stem = re.sub(r'[\\/:*?"<>|]+', "_", source_dwg.stem).strip() or "project"
        return f"{stem}_建筑施工图深化平面.dwg"
    return "建筑施工图深化平面.dwg"


def _validate_single_dwg_filename(name: Any, source_dwg: Path | None = None) -> str:
    """Validate single-segment .dwg filename without path traversal."""
    if name is None or (isinstance(name, str) and not name.strip()):
        return _default_output_name(source_dwg)
    if not isinstance(name, str):
        raise ValueError("output_name must be a string")
    cleaned = name.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or Path(cleaned).name != cleaned:
        raise ValueError(f"output_name must be a single filename without directories: {cleaned}")
    if Path(cleaned).suffix.lower() != ".dwg":
        raise ValueError(f"output_name must end with .dwg: {cleaned}")
    return cleaned


def _get_user_object_name(handle: int) -> str | None:
    """Query Win32 USER object name (desktop or window station)."""
    if not handle:
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    buf = ctypes.create_unicode_buffer(512)
    needed = wintypes.DWORD(0)
    ok = user32.GetUserObjectInformationW(
        wintypes.HANDLE(handle),
        UOI_NAME,
        buf,
        ctypes.sizeof(buf),
        ctypes.byref(needed),
    )
    if not ok:
        return None
    return buf.value


def inspect_desktop_context() -> dict[str, Any]:
    """Inspect current process WindowStation, ThreadDesktop, and InputDesktop."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetProcessWindowStation.restype = wintypes.HANDLE
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.restype = wintypes.BOOL

    winstation = _get_user_object_name(user32.GetProcessWindowStation())
    thread_desktop = _get_user_object_name(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()))

    input_desktop = None
    input_error = None
    h_input = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if h_input:
        try:
            input_desktop = _get_user_object_name(h_input)
        finally:
            user32.CloseDesktop(h_input)
    else:
        err = ctypes.get_last_error()
        input_error = f"OpenInputDesktop failed (Win32 error {err})"

    desktop_match = bool(thread_desktop and input_desktop and thread_desktop == input_desktop)
    scripts = {
        "skillRoot": str(SKILL_ROOT),
        "skillRootExists": SKILL_ROOT.is_dir(),
        "intakeScript": str(INTAKE_SCRIPT),
        "intakeExists": INTAKE_SCRIPT.is_file(),
        "drawScript": str(DRAW_SCRIPT),
        "drawExists": DRAW_SCRIPT.is_file(),
        "localRepairScript": str(LOCAL_REPAIR_SCRIPT),
        "localRepairExists": LOCAL_REPAIR_SCRIPT.is_file(),
        "indoorAcScript": str(INDOOR_AC_SCRIPT),
        "indoorAcExists": INDOOR_AC_SCRIPT.is_file(),
        "reviewScript": str(REVIEW_SCRIPT),
        "reviewExists": REVIEW_SCRIPT.is_file(),
    }
    return {
        "windowStation": winstation,
        "threadDesktop": thread_desktop,
        "inputDesktop": input_desktop,
        "inputDesktopError": input_error,
        "desktopMatch": desktop_match,
        "scripts": scripts,
    }


def _run_ps1(script: Path, script_args: list[str], *, timeout_seconds: float | None = None) -> dict[str, Any]:
    """Execute one whitelisted PowerShell script with shell=False and an outer wall-clock deadline."""
    allowed = {
        INTAKE_SCRIPT.resolve(),
        DRAW_SCRIPT.resolve(),
        LOCAL_REPAIR_SCRIPT.resolve(),
        INDOOR_AC_SCRIPT.resolve(),
        REVIEW_SCRIPT.resolve(),
    }
    resolved = script.resolve()
    if resolved not in allowed or not resolved.is_file():
        raise RuntimeError(f"Refused non-whitelisted or missing script: {script}")
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(resolved),
        *script_args,
    ]
    deadline = _clamp_timeout_seconds(timeout_seconds)
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=deadline,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"{resolved.name} exceeded outer deadline ({deadline:g}s)") from exc
    return {
        "exitCode": proc.returncode,
        "stdoutTail": proc.stdout[-4000:] if proc.stdout else "",
        "stderrTail": proc.stderr[-4000:] if proc.stderr else "",
    }


def _newest_subdir(parent: Path, pattern: str) -> Path | None:
    """Return newest matching subdirectory by mtime."""
    if not parent.is_dir():
        return None
    matches = [p for p in parent.glob(pattern) if p.is_dir()]
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_mtime)


def _sync_stairs_handles(
    draw_work: Path,
    review_basis_path: Path,
    run_root: Path | None = None,
) -> dict[str, Any]:
    """Write a derived review-basis.json with synced native stair handles without mutating the frozen basis in place."""
    parent_sha = _sha256_file(review_basis_path)
    plan_dir = _newest_subdir(draw_work, "plan-*")
    stairs_path = (plan_dir / "writer" / "stairs.json") if plan_dir else None
    smap: dict[str, str] = {}
    if stairs_path and stairs_path.is_file():
        stairs_data = json.loads(stairs_path.read_text(encoding="utf-8-sig"))
        smap = {item["key"]: item["handle"] for item in stairs_data if "key" in item and "handle" in item}

    if not smap:
        return {
            "effectiveBasisPath": str(review_basis_path),
            "derived": False,
            "parentBasisPath": str(review_basis_path),
            "parentBasisSHA256": parent_sha,
            "derivedBasisSHA256": parent_sha,
            "syncedMap": {},
        }

    basis = json.loads(review_basis_path.read_text(encoding="utf-8-sig"))
    stairs_list = basis.get("constructionDepth", {}).get("stairs", [])
    updated = 0
    for entry in stairs_list:
        h = entry.get("handle")
        if h in smap:
            entry["handle"] = smap[h]
            updated += 1

    target_dir = run_root if run_root is not None else draw_work
    target_dir.mkdir(parents=True, exist_ok=True)
    derived_path = target_dir / "derived-review-basis.json"
    _atomic_write_json(derived_path, basis)
    derived_sha = _sha256_file(derived_path)
    receipt = {
        "effectiveBasisPath": str(derived_path),
        "derived": True,
        "parentBasisPath": str(review_basis_path),
        "parentBasisSHA256": parent_sha,
        "derivedBasisSHA256": derived_sha,
        "stairsUpdated": updated,
        "syncedMap": smap,
    }
    _atomic_write_json(target_dir / "stairs-sync-receipt.json", receipt)
    return receipt


def _summarize_review(review: dict[str, Any]) -> dict[str, Any]:
    """Extract key status fields from review.json for concise reporting."""
    return {
        "verified": bool(review.get("verified") is True),
        "releaseState": review.get("releaseState"),
        "allRulesPassed": review.get("allRulesPassed"),
        "drawingSHA256": review.get("drawingSHA256"),
        "deliveryFileCount": len(review.get("deliveryFiles") or []),
        "issueCount": len(review.get("issues") or []),
        "pendingCount": len(review.get("pendingItems") or []),
        "diagnosticLayouts": review.get("diagnosticLayouts"),
    }


def publish_verified_candidate(
    project_root: Path | str,
    stamp: str,
    cand_dwg: Path | str,
    audit_dir: Path | str | None,
    *,
    pending_authorization: dict[str, Any] | Path | str | None = None,
) -> dict[str, Any]:
    """Verify final review report via shared 3-state release admission before atomically publishing to 交付\\<stamp>."""
    if not audit_dir:
        return {"published": False, "releaseState": "rejected", "allRulesPassed": False, "reason": "Audit directory missing"}
    admission = _load_release_admission()
    return admission.publish_reviewed_directory(
        Path(project_root) / "交付" / stamp, cand_dwg, audit_dir, pending_authorization=pending_authorization)


class JobManager(BaseJobManager):
    """Background job tracker binding liveness checks through this module's patchable _is_pid_alive."""

    def __init__(self, state_dir: Path | None = None) -> None:
        super().__init__(state_dir=state_dir, pid_alive_fn=lambda pid: _is_pid_alive(pid))


_DEFAULT_STATE_DIR = Path(
    os.environ.get("CAD_PLAN_MCP_STATE_DIR")
    or (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PlanAutomationCache" / "mcp-jobs")
)
JOBS = JobManager(state_dir=_DEFAULT_STATE_DIR)


_INTAKE_ALLOWED_ARGS = frozenset({
    "source_dwg",
    "work_directory",
    "job_manifest",
    "extra_inputs",
    "review_records",
    "unread_scope",
    "retry_failed",
    "request_id",
    "wait_seconds",
    "timeout_seconds",
})


_INTAKE_INTERNAL_ARGS = frozenset({"_run_id", "_expected_input_digests"})


def _validate_intake_args(args: dict[str, Any], *, allow_internal: bool = False) -> dict[str, Any]:
    """Validate public cad_plan_intake parameters (additionalProperties: false; expectedInputDigests internal-only)."""
    from plan_intake_binding import normalize_inputs_manifest  # type: ignore[import-not-found]

    allowed = _INTAKE_ALLOWED_ARGS | (_INTAKE_INTERNAL_ARGS if allow_internal else frozenset())
    unknown = sorted(k for k in args if k not in allowed)
    if unknown:
        raise ValueError(f"cad_plan_intake contains unsupported arguments: {', '.join(unknown)}")
    if "retry_failed" in args and args["retry_failed"] is not None and not isinstance(args["retry_failed"], bool):
        raise ValueError("retry_failed must be a boolean")
    if "job_manifest" in args and args["job_manifest"] is not None and not isinstance(args["job_manifest"], str):
        raise ValueError("job_manifest must be a string")
    return normalize_inputs_manifest(
        job_manifest=args.get("job_manifest"),
        extra_inputs=args.get("extra_inputs"),
        review_records=args.get("review_records"),
        unread_scope=args.get("unread_scope"),
        expected_input_digests=args.get("_expected_input_digests"),
    )


def _exec_intake(args: dict[str, Any]) -> dict[str, Any]:
    from plan_intake_binding import read_and_verify_intake_run_receipt  # type: ignore[import-not-found]

    src = _validate_dwg_path(args.get("source_dwg", ""), must_exist=True)
    work_raw = args.get("work_directory")
    if not isinstance(work_raw, str) or not work_raw.strip():
        raise ValueError("work_directory is required")
    work_dir = Path(work_raw.strip())
    _load_release_admission().protect_candidate_path(work_dir)
    manifest_payload = _validate_intake_args(args, allow_internal=True)
    if manifest_payload.get("expectedInputDigests") is None:
        _, exp_digests = _compute_request_digest_with_expected("cad_plan_intake", args)
        manifest_payload["expectedInputDigests"] = exp_digests
    src_tag = (manifest_payload.get("expectedInputDigests") or {}).get("sourceDwg")
    expected_source_sha = src_tag.get("sha256") if isinstance(src_tag, dict) else src_tag

    run_id = str(args.get("_run_id") or "").strip() or _unique_stamp()
    reservation_token = uuid.uuid4().hex
    manifest_payload["runId"] = run_id
    manifest_payload["reservationToken"] = reservation_token
    run_dir = work_dir / f"intake-{run_id}"
    run_dir.mkdir(parents=True, exist_ok=False)
    _atomic_write_json(
        run_dir / ".intake-mcp-reserved.json",
        {"runId": run_id, "reservationToken": reservation_token, "pid": os.getpid()},
    )
    manifest_path = run_dir / "intake-inputs-manifest.json"
    _atomic_write_json(manifest_path, manifest_payload)

    timeout = args.get("timeout_seconds")
    res = _run_ps1(
        INTAKE_SCRIPT,
        ["-Source", str(src), "-WorkDirectory", str(run_dir), "-InputsManifest", str(manifest_path)],
        timeout_seconds=timeout,
    )
    if res["exitCode"] != 0:
        raise RuntimeError(f"Intake failed (exitCode={res['exitCode']}): {res['stderrTail'] or res['stdoutTail']}")
    receipt = read_and_verify_intake_run_receipt(run_dir, expected_source_sha=expected_source_sha, expected_run_id=run_id)
    products = receipt["products"]
    summary_data = json.loads(Path(products["intake-summary.json"]["path"]).read_text(encoding="utf-8-sig"))
    ws_sum = summary_data.get("websiteConfirmationSummary") or {}
    cl = summary_data.get("confirmationChecklist") or {}
    return {
        **res,
        "runId": receipt["runId"],
        "runDir": str(run_dir),
        "runReceiptJson": str(run_dir / "intake-run-receipt.json"),
        "surveyDir": receipt["surveyDirectory"],
        "surveyJson": receipt["surveyJson"],
        "summaryJson": products["intake-summary.json"]["path"],
        "confirmationMd": products["intake-confirmation.md"]["path"],
        "planDraftJson": products["plan-draft.json"]["path"],
        "reviewBasisDraftJson": products["review-basis-draft.json"]["path"],
        "p0EvidenceDraftJson": products["p0-evidence-draft.json"]["path"],
        "timingBreakdownJson": products["timing-breakdown.json"]["path"],
        "roundInputCoverageStatus": receipt.get("roundInputCoverageStatus"),
        "roundInputCoverageComplete": receipt.get("roundInputCoverageComplete"),
        "confirmationChecklistCount": cl.get("totalItems"),
        "websiteConfirmationSummary": ws_sum,
    }


def _exec_local_repair(args: dict[str, Any]) -> dict[str, Any]:
    src = _validate_dwg_path(args.get("source_dwg", ""), must_exist=True)
    drw = _validate_dwg_path(args.get("drawing_dwg", ""), must_exist=True)
    repair_spec = Path(str(args.get("repair_spec", "")).strip())
    if not str(repair_spec) or not repair_spec.is_file():
        raise FileNotFoundError(f"repair_spec not found: {repair_spec}")
    out_dwg = _validate_dwg_path(args.get("output_dwg", ""), must_exist=False)
    work_raw = args.get("work_directory")
    if not isinstance(work_raw, str) or not work_raw.strip():
        raise ValueError("work_directory is required")
    stamp = _unique_stamp()
    work_dir = Path(work_raw.strip()) / f"local-repair-{stamp}"
    admission = _load_release_admission()
    admission.protect_candidate_path(work_dir)
    admission.protect_candidate_path(out_dwg)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dwg.parent.mkdir(parents=True, exist_ok=True)

    ps_args = [
        "-Source", str(src),
        "-Drawing", str(drw),
        "-RepairSpec", str(repair_spec),
        "-Output", str(out_dwg),
        "-WorkDirectory", str(work_dir),
    ]
    basis_raw = args.get("review_basis")
    if isinstance(basis_raw, str) and basis_raw.strip():
        basis = Path(basis_raw.strip())
        if not basis.is_file():
            raise FileNotFoundError(f"review_basis not found: {basis}")
        ps_args.extend(["-Basis", str(basis)])
    layouts = args.get("layouts")
    if isinstance(layouts, list) and layouts:
        ps_args.extend(["-Layouts", ",".join(str(x) for x in layouts)])
    plot_check = bool(args.get("plot_check", False))
    if plot_check:
        ps_args.append("-PlotCheck")

    res = _run_ps1(LOCAL_REPAIR_SCRIPT, ps_args, timeout_seconds=args.get("timeout_seconds"))
    if res["exitCode"] != 0 or not out_dwg.is_file():
        raise RuntimeError(
            f"Invoke-PlanLocalRepair.ps1 failed (exitCode={res['exitCode']}): "
            f"{res['stderrTail'] or res['stdoutTail']}"
        )
    return {
        "stamp": stamp,
        "workDirectory": str(work_dir),
        "repairedDwg": str(out_dwg),
        "repairedSHA256": _sha256_file(out_dwg),
        "plotCheck": plot_check,
        "releaseState": "candidate_unreviewed",
        "published": False,
        "repairResult": res,
    }


def _exec_draw_and_publish(args: dict[str, Any]) -> dict[str, Any]:
    proj_raw = args.get("project_root")
    if not isinstance(proj_raw, str) or not proj_raw.strip():
        raise ValueError("project_root is required")
    proj = Path(proj_raw.strip())
    src = _validate_dwg_path(args.get("source_dwg", ""), must_exist=True)
    plan_spec = Path(str(args.get("plan_spec", "")).strip())
    review_basis = Path(str(args.get("review_basis", "")).strip())
    for label, p in [("plan_spec", plan_spec), ("review_basis", review_basis)]:
        if not str(p) or not p.is_file():
            raise FileNotFoundError(f"{label} not found: {p}")
    ac_raw = str(args.get("ac_model") or "").strip()
    ac_model: Path | None = None
    if ac_raw:
        ac_model = Path(ac_raw)
        if not ac_model.is_file():
            raise FileNotFoundError(f"ac_model not found: {ac_model}")

    stage = str(args.get("stage") or "publish").strip().lower()
    if stage not in ("candidate", "publish"):
        raise ValueError(f"Unsupported stage (expected 'candidate' or 'publish'): {stage}")

    output_name = _validate_single_dwg_filename(args.get("output_name"), source_dwg=src)
    stamp = str(args.get("_stamp") or "").strip() or _unique_stamp()
    run_root = proj / "runs" / stamp
    _load_release_admission().protect_candidate_path(run_root)
    draw_work = run_root / "draw-work"
    rev_work = run_root / "final-review"
    cand_dir = run_root / "candidate"
    for d in (draw_work, rev_work, cand_dir):
        d.mkdir(parents=True, exist_ok=True)

    cand_dwg = cand_dir / output_name
    timeout = args.get("timeout_seconds")
    ps_draw_args = [
        "-Source", str(src),
        "-PlanSpec", str(plan_spec),
        "-ReviewBasis", str(review_basis),
        "-Stage", "candidate",
        "-Output", str(cand_dwg),
        "-WorkDirectory", str(draw_work),
    ]
    if ac_model is not None:
        ps_draw_args.extend(["-AcModel", str(ac_model)])
    # Always draw with -Stage candidate first so Invoke-PlanRelease does NOT run a premature duplicate final review!
    draw_res = _run_ps1(DRAW_SCRIPT, ps_draw_args, timeout_seconds=timeout)
    if draw_res["exitCode"] != 0 or not cand_dwg.is_file():
        raise RuntimeError(
            f"Invoke-PlanDraw.ps1 failed (exitCode={draw_res['exitCode']}): "
            f"{draw_res['stderrTail'] or draw_res['stdoutTail']}"
        )

    stairs_sync = _sync_stairs_handles(draw_work, review_basis, run_root=run_root)
    effective_basis = Path(stairs_sync["effectiveBasisPath"])

    if stage == "candidate":
        return {
            "stamp": stamp,
            "stage": "candidate",
            "runRoot": str(run_root),
            "candidateDwg": str(cand_dwg),
            "candidateSHA256": _sha256_file(cand_dwg),
            "stairsSync": stairs_sync,
            "effectiveReviewBasis": str(effective_basis),
            "drawResult": draw_res,
            "published": False,
            "releaseState": "candidate_unreviewed",
            "allRulesPassed": False,
        }

    formal = _exec_review({
        "source_dwg": str(src), "drawing_dwg": str(cand_dwg), "review_basis": str(effective_basis),
        "basis_directory": str(review_basis.parent), "work_directory": str(rev_work),
        "publish_directory": str(proj / "交付" / stamp), "pending_authorization": args.get("pending_authorization"),
        "final": True, "timeout_seconds": timeout,
    })
    return {"stamp": stamp, "stage": "publish", "runRoot": str(run_root), "candidateDwg": str(cand_dwg),
            "stairsSync": stairs_sync, "effectiveReviewBasis": str(effective_basis), "drawResult": draw_res, **formal}



def _exec_review(args: dict[str, Any]) -> dict[str, Any]:
    src = _validate_dwg_path(args.get("source_dwg", ""), must_exist=True)
    drw = _validate_dwg_path(args.get("drawing_dwg", ""), must_exist=True)
    basis = Path(str(args.get("review_basis", "")).strip())
    if not str(basis) or not basis.is_file():
        raise FileNotFoundError(f"review_basis not found: {basis}")
    work_raw = args.get("work_directory")
    if not isinstance(work_raw, str) or not work_raw.strip():
        raise ValueError("work_directory is required")
    work_dir = Path(work_raw.strip())
    _load_release_admission().protect_candidate_path(work_dir)
    is_final = True if args.get("final") is None else bool(args.get("final"))
    destination = args.get("publish_directory")
    if destination and (not is_final or Path(destination).exists()):
        raise ValueError("Publication requires a full final review and a new delivery directory")
    work_dir.mkdir(parents=True, exist_ok=True)
    audit_id = uuid.uuid4().hex
    audit_dir = work_dir / f"audit-{audit_id}"
    ps_args = ["-Source", str(src), "-Drawing", str(drw), "-Basis", str(basis),
               "-WorkDirectory", str(work_dir), "-AuditId", audit_id]
    auth = args.get("pending_authorization")
    if isinstance(auth, dict):
        auth_path = work_dir / f"authorization-{audit_id}.json"
        _atomic_write_json(auth_path, auth)
        auth = str(auth_path)
    if auth:
        ps_args.extend(["-PendingAuthorization", str(auth)])
    basis_dir_raw = args.get("basis_directory")
    if isinstance(basis_dir_raw, str) and basis_dir_raw.strip():
        ps_args.extend(["-BasisDirectory", basis_dir_raw.strip()])
    if is_final:
        ps_args.append("-Final")
    rev_res = _run_ps1(REVIEW_SCRIPT, ps_args, timeout_seconds=args.get("timeout_seconds"))
    ok = rev_res["exitCode"] == 0
    receipt = audit_dir / "review.json"
    summary = _summarize_review(json.loads(receipt.read_text("utf-8-sig"))) if receipt.is_file() else None
    if summary is None:
        # Never infer success from a subprocess exit code or from another run's receipt.
        return {"auditDir": str(audit_dir) if audit_dir.is_dir() else None,
                "published": False, "releaseState": "rejected", "allRulesPassed": False,
                "reviewResult": rev_res, "reviewSummary": None, "reviewIncomplete": True,
                "reason": rev_res.get("stderrTail") or rev_res.get("stdoutTail") or
                          f"Missing review receipt for {audit_id} (exitCode={rev_res['exitCode']})"}
    rel_state = (summary.get("releaseState") if summary else None) if ok and is_final else ("rejected" if not ok else None)
    result = {"auditDir": str(audit_dir) if audit_dir.is_dir() else None, "published": False,
              "reviewResult": rev_res, "reviewSummary": summary,
              "releaseState": rel_state}
    if ok and destination:
        # The MCP worker owns promotion. A timed-out review subprocess can never publish on its own.
        result.update(_load_release_admission().publish_reviewed_directory(destination, drw, audit_dir,
                                                                         expected_source=src, expected_basis=basis))
    return result



def _exec_assemble_spec(args: dict[str, Any]) -> dict[str, Any]:
    from plan_spec_assembler import assemble_plan_bundle  # type: ignore[import-not-found]

    src = _validate_dwg_path(args.get("source_dwg", ""), must_exist=True)
    intake_raw = str(args.get("intake_dir") or "").strip()
    output_raw = str(args.get("output_dir") or "").strip()
    if not intake_raw:
        raise ValueError("intake_dir is required")
    if not output_raw:
        raise ValueError("output_dir is required")
    intake_dir = Path(intake_raw)
    output_dir = Path(output_raw)
    decisions = args.get("decisions")
    if not intake_dir.is_dir():
        raise FileNotFoundError(f"intake_dir not found: {intake_dir}")
    _load_release_admission().protect_candidate_path(output_dir)
    strict = True if args.get("strict") is None else bool(args.get("strict"))
    return assemble_plan_bundle(
        src,
        intake_dir,
        decisions,
        output_dir,
        skill_root=SKILL_ROOT,
        strict=strict,
    )


def _exec_indoor_ac(args: dict[str, Any]) -> dict[str, Any]:
    drw = _validate_dwg_path(args.get("drawing_dwg", ""), must_exist=True)
    basis_raw = str(args.get("review_basis") or "").strip()
    if not basis_raw:
        raise ValueError("review_basis is required")
    basis = Path(basis_raw)
    if not basis.is_file():
        raise FileNotFoundError(f"review_basis not found: {basis}")
    out_dwg = _validate_dwg_path(args.get("output_dwg", ""), must_exist=False)
    work_raw = args.get("work_directory")
    if not isinstance(work_raw, str) or not work_raw.strip():
        raise ValueError("work_directory is required")
    stamp = _unique_stamp()
    work_dir = Path(work_raw.strip()) / f"indoor-ac-{stamp}"
    admission = _load_release_admission()
    admission.protect_candidate_path(work_dir)
    admission.protect_candidate_path(out_dwg)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dwg.parent.mkdir(parents=True, exist_ok=True)

    res = _run_ps1(
        INDOOR_AC_SCRIPT,
        ["-Drawing", str(drw), "-Basis", str(basis), "-Output", str(out_dwg), "-WorkDirectory", str(work_dir)],
        timeout_seconds=args.get("timeout_seconds"),
    )
    if res["exitCode"] != 0 or not out_dwg.is_file():
        raise RuntimeError(
            f"Invoke-PlanIndoorAC.ps1 failed (exitCode={res['exitCode']}): {res['stderrTail'] or res['stdoutTail']}"
        )
    return {
        "stamp": stamp,
        "workDirectory": str(work_dir),
        "repairedDwg": str(out_dwg),
        "repairedSHA256": _sha256_file(out_dwg),
        "releaseState": "candidate_unreviewed",
        "published": False,
        "acResult": res,
    }




from plan_mcp_transport import TOOLS_SCHEMA, _StreamableHttpHandler, serve_http, serve_stdio  # noqa: E402

def _start_idempotent_job(kind: str, args: dict[str, Any], exec_fn: Any, *, wait_sec: float) -> tuple[dict[str, Any], bool]:
    """Atomically start, replay, or retry a background job with crash-window sealed-delivery recovery."""
    if kind == "cad_plan_intake":
        _validate_intake_args(args)
    retry_failed = bool(args.get("retry_failed", False)) if kind == "cad_plan_intake" else False
    raw_req_id = args.get("request_id")
    req_id = raw_req_id.strip() if isinstance(raw_req_id, str) and raw_req_id.strip() else None

    expected_input_digests: dict[str, Any] | None = None
    if kind == "cad_plan_intake":
        computed_digest, expected_input_digests = _compute_request_digest_with_expected(kind, args)
        req_digest = computed_digest if req_id else None
    else:
        req_digest = _compute_request_digest(kind, args) if req_id else None

    # F21: Precompute review drawing SHA-256 BEFORE acquiring JOBS._lock to avoid disk I/O under global lock.
    precomputed_review_drawing_sha: str | None = None
    if kind == "cad_plan_review_final":
        drw_raw = args.get("drawing_dwg")
        if isinstance(drw_raw, str) and drw_raw.strip() and Path(drw_raw.strip()).is_file():
            precomputed_review_drawing_sha = _sha256_file(Path(drw_raw.strip()))

    def _build_call_and_meta(job_id: str, attempt_count: int, previous_job_id: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        call_args = dict(args)
        target_meta: dict[str, Any] = {"attemptCount": attempt_count, "previousJobId": previous_job_id}
        if kind == "cad_plan_intake":
            call_args["_run_id"] = f"{_unique_stamp()}-{job_id[:6]}"
            call_args["_expected_input_digests"] = expected_input_digests
            target_meta["runId"] = call_args["_run_id"]
        elif kind == "cad_plan_draw_and_publish" and isinstance(args.get("project_root"), str) and args["project_root"].strip():
            stamp = _unique_stamp()
            call_args["_stamp"] = stamp
            target_meta["stamp"] = stamp
            if str(args.get("stage") or "publish").strip().lower() == "publish":
                target_meta["publishDirectory"] = str(Path(args["project_root"].strip()) / "交付" / stamp)
        elif kind == "cad_plan_review_final":
            pub = args.get("publish_directory")
            if isinstance(pub, str) and pub.strip():
                target_meta["publishDirectory"] = pub.strip()
            if precomputed_review_drawing_sha:
                target_meta["drawingSHA256"] = precomputed_review_drawing_sha
        return call_args, target_meta

    prepared: dict[str, dict[str, Any]] = {}

    def _meta_factory(job_id: str, attempt_count: int, previous_job_id: str | None) -> dict[str, Any]:
        c_args, t_meta = _build_call_and_meta(job_id, attempt_count, previous_job_id)
        prepared[job_id] = c_args
        return t_meta

    def _fn_factory(job_id: str, attempt_count: int, previous_job_id: str | None) -> Any:
        c_args = prepared.pop(job_id)
        return lambda: exec_fn(c_args)

    job_id, replay, conflict, is_replay = JOBS.claim_or_start_request(
        kind,
        _fn_factory,
        request_id=req_id,
        request_digest=req_digest,
        retry_failed=retry_failed,
        target_meta_factory=_meta_factory,
    )
    if conflict is not None:
        return conflict, True
    if is_replay and replay is not None:
        if replay.get("status") == "running" and wait_sec > 0 and job_id and job_id in getattr(JOBS, "_jobs", {}):
            replay = {**JOBS.wait_and_snapshot(str(job_id), wait_sec), "idempotentReplay": True, "requestId": req_id}
        # F20: Reject pre-upgrade succeeded cad_plan_intake replays that lack v2026.12.10.4 receipt/summary fields.
        if kind == "cad_plan_intake" and replay.get("status") == "succeeded":
            res_obj = replay.get("result")
            if not isinstance(res_obj, dict) or not res_obj.get("runReceiptJson"):
                return {
                    "legacyReplayIncompatible": True,
                    "requestId": req_id,
                    "existingJobId": replay.get("jobId"),
                    "releaseState": "rejected",
                    "published": False,
                    "reason": "该 request_id 对应升级前的旧版 cad_plan_intake 成功记录（缺少 intake-run-receipt.json 与新版确认摘要），请使用新的 request_id 重新发起体检。",
                }, True
        return replay, replay.get("status") in ("failed", "interrupted")

    assert job_id is not None
    snap = JOBS.wait_and_snapshot(job_id, wait_sec)
    if req_id:
        snap["requestId"] = req_id
    return snap, snap.get("status") in ("failed", "interrupted")


def _call_tool(name: str, arguments: dict[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """Dispatch a single MCP tools/call request cleanly."""
    args = arguments or {}
    if name == "cad_host_preflight":
        return inspect_desktop_context(), False

    wait_sec = _clamp_wait_seconds(args.get("wait_seconds"), default=25.0)
    if name == "cad_plan_intake":
        return _start_idempotent_job("cad_plan_intake", args, _exec_intake, wait_sec=wait_sec)

    if name == "cad_plan_assemble_spec":
        return _exec_assemble_spec(args), False

    if name == "cad_plan_draw_and_publish":
        return _start_idempotent_job("cad_plan_draw_and_publish", args, _exec_draw_and_publish, wait_sec=wait_sec)

    if name == "cad_plan_local_repair":
        return _start_idempotent_job("cad_plan_local_repair", args, _exec_local_repair, wait_sec=wait_sec)

    if name == "cad_plan_indoor_ac":
        return _start_idempotent_job("cad_plan_indoor_ac", args, _exec_indoor_ac, wait_sec=wait_sec)

    if name == "cad_plan_review_final":
        return _start_idempotent_job("cad_plan_review_final", args, _exec_review, wait_sec=wait_sec)

    if name == "cad_job_status":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise ValueError("job_id is required")
        snap = JOBS.wait_and_snapshot(job_id, wait_sec)
        return snap, snap.get("status") in ("failed", "interrupted")

    raise KeyError(f"Unknown tool: {name}")


def handle_jsonrpc(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request or notification; return None for notifications."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

    has_id = "id" in msg
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if not has_id or (isinstance(method, str) and method.startswith("notifications/")):
        return None

    try:
        if method == "initialize":
            client_ver = params.get("protocolVersion") if isinstance(params, dict) else None
            proto = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else "2024-11-05"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "cad-plan-automation", "version": "1.2.0"},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}}
        if method == "tools/call":
            tname = params.get("name")
            targs = params.get("arguments")
            try:
                payload, is_err = _call_tool(tname, targs)
            except Exception as exc:  # noqa: BLE001
                payload = {"error": f"{type(exc).__name__}: {exc}"}
                is_err = True
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text}],
                    "isError": bool(is_err),
                },
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"},
        }








def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Whitelisted CAD Plan Automation MCP server")
    parser.add_argument("--http", action="store_true", help="Serve Streamable HTTP instead of Stdio")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=18765, help="HTTP listen port (default: 18765)")
    ns = parser.parse_args(argv)
    if ns.http:
        return serve_http(ns.host, ns.port)
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
