"""Background job persistence, PID liveness reconciliation, and sealed crash-window recovery for MCP."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import traceback
from typing import Any, Callable, Iterator
import uuid

from plan_release_admission import COMPLETION_CONTRACT, RELEASE_STATES


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x00000102
STILL_ACTIVE = 259
_JOB_ID_RE = re.compile(r"^[0-9a-f]{8,64}$")


def _safe_job_file(state_dir: Path, job_id: str) -> Path | None:
    """Validate job_id strictly as hex and ensure resolved path stays inside state_dir."""
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        return None
    root = state_dir.resolve()
    cand = (root / f"job-{job_id}.json").resolve()
    if cand.parent != root:
        return None
    return cand


def sha256_file(path: Path) -> str:
    """Compute uppercase SHA-256 hex digest for a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Atomically persist JSON to disk via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def is_pid_alive(pid: Any) -> bool:
    """Return True if a local OS process PID is currently alive."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_proc = kernel32.OpenProcess
        open_proc.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        open_proc.restype = wintypes.HANDLE
        wait_single = kernel32.WaitForSingleObject
        wait_single.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        wait_single.restype = wintypes.DWORD
        get_exit = kernel32.GetExitCodeProcess
        get_exit.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        get_exit.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = (wintypes.HANDLE,)
        close_handle.restype = wintypes.BOOL

        handle = open_proc(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, int(pid))
        if not handle:
            handle = open_proc(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                code = wintypes.DWORD(0)
                return bool(get_exit(handle, ctypes.byref(code))) and int(code.value) == STILL_ACTIVE
            finally:
                close_handle(handle)
        try:
            return int(wait_single(handle, 0)) == WAIT_TIMEOUT
        finally:
            close_handle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def file_digest_or_tag(raw: Any) -> Any:
    """Return uppercase SHA-256 for a readable file, or a deterministic missing/unreadable tag (F9)."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    s = str(raw).strip()
    if not s:
        return ""
    p = Path(s)
    if p.is_file():
        resolved = str(p.resolve())
        try:
            return {"path": resolved, "sha256": sha256_file(p)}
        except OSError as exc:
            return {"path": resolved, "unreadable": True, "error": f"{type(exc).__name__}: {exc}"}
    return {"path": str(p), "missing": True}


def compute_request_digest_with_expected(kind: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Compute a deterministic request digest and stable-keyed expected input digests in one pass (F6, F9)."""
    digest_fields: dict[str, Any] = {"kind": kind}
    file_keys = {
        "source_dwg", "drawing_dwg", "plan_spec", "review_basis", "repair_spec",
        "ac_model", "pending_authorization", "decisions", "job_manifest",
    }
    path_keys = {
        "project_root", "work_directory", "publish_directory", "basis_directory",
        "output_dwg", "intake_dir", "output_dir",
    }
    skip_keys = {"wait_seconds", "timeout_seconds", "request_id", "retry_failed"}
    expected_inputs: dict[str, Any] = {"extraInputs": {}, "extraInputsList": [], "extraInputsByRawPath": {}}

    for key in sorted(args):
        if key in skip_keys or key.startswith("_"):
            continue
        val = args[key]
        if key in file_keys:
            tag = file_digest_or_tag(val)
            digest_fields[key] = tag
            if key == "source_dwg" and isinstance(tag, dict):
                expected_inputs["sourceDwg"] = tag
            elif key == "job_manifest" and isinstance(tag, dict):
                expected_inputs["jobManifest"] = tag
        elif key == "extra_inputs" and isinstance(val, list):
            norm_items: list[Any] = []
            for item in val:
                if isinstance(item, str):
                    raw_s = item.strip()
                    tag = file_digest_or_tag(raw_s)
                    norm_items.append({"path": tag})
                    expected_inputs["extraInputsList"].append(tag)
                    if raw_s:
                        expected_inputs["extraInputsByRawPath"][raw_s] = tag
                    if isinstance(tag, dict) and tag.get("path"):
                        expected_inputs["extraInputs"][tag["path"]] = tag
                elif isinstance(item, dict):
                    copied = dict(item)
                    raw_p = str(item.get("path") or "").strip()
                    tag = file_digest_or_tag(raw_p)
                    copied["path"] = tag
                    norm_items.append(copied)
                    expected_inputs["extraInputsList"].append(tag)
                    if raw_p:
                        expected_inputs["extraInputsByRawPath"][raw_p] = tag
                    if isinstance(tag, dict) and tag.get("path"):
                        expected_inputs["extraInputs"][tag["path"]] = tag
                else:
                    norm_items.append(item)
            digest_fields[key] = norm_items
        elif key == "review_records" and isinstance(val, list):
            norm_recs: list[Any] = []
            for rec in val:
                if isinstance(rec, dict):
                    copied = dict(rec)
                    raw_p = copied.get("path")
                    if isinstance(raw_p, str) and raw_p.strip():
                        copied["path"] = str(Path(raw_p.strip()).resolve())
                    norm_recs.append(copied)
                else:
                    norm_recs.append(rec)
            digest_fields[key] = norm_recs
        elif key in path_keys and isinstance(val, str) and val.strip():
            digest_fields[key] = str(Path(val.strip()).resolve())
        else:
            digest_fields[key] = val

    canonical = json.dumps(digest_fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest().upper(), expected_inputs


def compute_request_digest(kind: str, args: dict[str, Any]) -> str:
    """Compute a deterministic digest covering candidate, companion inputs, authorization, basis, and destination."""
    req_digest, _ = compute_request_digest_with_expected(kind, args)
    return req_digest


def summarize_review(review: dict[str, Any]) -> dict[str, Any]:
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


def verify_sealed_delivery_batch(dest: Path, *, expected_drawing_sha: str | None = None) -> dict[str, Any] | None:
    """Verify an already-promoted delivery directory on disk before recovering from a crash window."""
    if not dest.is_dir():
        return None
    seal_file = dest / "review-completed.json"
    review_file = dest / "review.json"
    if not seal_file.is_file() or not review_file.is_file():
        return None
    try:
        seal = json.loads(seal_file.read_text(encoding="utf-8-sig"))
        review = json.loads(review_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(seal, dict) or not isinstance(review, dict):
        return None
    if seal.get("contract") and seal.get("contract") != COMPLETION_CONTRACT:
        return None
    if sha256_file(review_file) != str(seal.get("reviewSHA256") or "").upper():
        return None
    rel_state = review.get("releaseState")
    if rel_state not in RELEASE_STATES[:2] or review.get("verified") is not True:
        return None
    drawing_sha = str(review.get("drawingSHA256") or "").upper()
    if not drawing_sha or drawing_sha != str(seal.get("drawingSHA256") or "").upper():
        return None
    if expected_drawing_sha and drawing_sha != str(expected_drawing_sha).upper():
        return None
    dwgs = [p for p in dest.iterdir() if p.is_file() and p.suffix.lower() == ".dwg"]
    if len(dwgs) != 1 or sha256_file(dwgs[0]) != drawing_sha:
        return None
    ev_digests = review.get("evidenceDigests") or {}
    p0_indep = dest / "p0-independent.json"
    exp_p0 = ev_digests.get("p0-independent.json") if isinstance(ev_digests, dict) else None
    if not p0_indep.is_file() or not exp_p0 or sha256_file(p0_indep) != str(exp_p0).upper():
        return None
    from plan_review_equivalence import verify_outer_evidence
    try:
        from plan_review_equivalence import verify_source_accounting
        verify_source_accounting(dest, review)
        verify_outer_evidence(dest,review)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return None
    dest_root = dest.resolve()
    verified_sources = []
    for item in review.get("deliveryFiles") or []:
        if not isinstance(item, dict) or not item.get("name"):
            return None
        name = str(item["name"])
        if Path(name).name != name or "/" in name or "\\" in name or name in (".", ".."):
            return None
        promoted = (dest_root / name).resolve()
        expected = str(item.get("sha256") or "").upper()
        if promoted.parent != dest_root or not promoted.is_file() or sha256_file(promoted) != expected:
            return None
        # Keep the verified PDF binding on recovery without exposing paths from the original audit.
        verified_sources.append({"name": name, "sha256": expected})
    return {
        "published": True,
        "recoveredFromSealedDelivery": True,
        "deliveryDir": str(dest),
        "drawingDwg": str(dwgs[0]),
        "drawingSHA256": drawing_sha,
        "verifiedDeliverySources": verified_sources,
        "releaseState": rel_state,
        "allRulesPassed": bool(review.get("allRulesPassed") is True),
        "reviewSummary": summarize_review(review),
    }


class BaseJobManager:
    """Thread-safe background job tracker with on-disk JSON persistence and crash-window recovery."""

    def __init__(
        self,
        state_dir: Path | None = None,
        *,
        pid_alive_fn: Callable[[Any], bool] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._request_index: dict[str, dict[str, Any]] = {}
        self._state_dir = state_dir
        self._pid_alive_fn = pid_alive_fn or is_pid_alive

    def _persist(self, job_id: str, snapshot: dict[str, Any]) -> None:
        if self._state_dir is None:
            return
        target = _safe_job_file(self._state_dir, str(job_id))
        if target is None:
            return
        try:
            atomic_write_json(target, snapshot)
        except OSError:
            pass

    def _persist_required(self, job_id: str, snapshot: dict[str, Any]) -> Path | None:
        """Persist job record strictly, raising OSError on failure (F18)."""
        if self._state_dir is None:
            return None
        target = _safe_job_file(self._state_dir, str(job_id))
        if target is None:
            raise ValueError(f"Invalid job_id for persistence: {job_id}")
        atomic_write_json(target, snapshot)
        return target

    @contextmanager
    def _request_file_lock(self, request_id: str | None, *, timeout_seconds: float = 30.0) -> Iterator[None]:
        """OS-kernel cross-process exclusive lock on a permanent lock file never unlinked by waiters (F3)."""
        if self._state_dir is None or not request_id:
            yield
            return
        self._state_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:24]
        lock_path = self._state_dir / f"req-{key}.flock"
        deadline = time.monotonic() + timeout_seconds
        fh = lock_path.open("a+b")
        locked = False
        try:
            if os.name == "nt":
                import msvcrt
                while True:
                    try:
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Timed out waiting for cross-process request lock: {request_id}")
                        time.sleep(0.01)
            else:
                import fcntl
                while True:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Timed out waiting for cross-process request lock: {request_id}")
                        time.sleep(0.01)
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()

    def _request_index_path(self, request_id: str) -> Path | None:
        if self._state_dir is None:
            return None
        key = hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:24]
        return self._state_dir / f"req-{key}.json"

    def _reconcile_persisted_snapshot(self, snap: dict[str, Any]) -> dict[str, Any]:
        """Reconcile a disk-loaded running snapshot when its worker PID is no longer alive."""
        if snap.get("status") != "running":
            return snap
        pid = snap.get("pid")
        if self._pid_alive_fn(pid):
            return snap
        meta = snap.get("targetMeta") if isinstance(snap.get("targetMeta"), dict) else {}
        pub_raw = meta.get("publishDirectory")
        if isinstance(pub_raw, str) and pub_raw.strip():
            recovered = verify_sealed_delivery_batch(
                Path(pub_raw.strip()),
                expected_drawing_sha=meta.get("drawingSHA256"),
            )
            if recovered is not None:
                snap = dict(snap)
                snap["status"] = "succeeded"
                snap["jobStatus"] = "succeeded"
                snap["releaseState"] = recovered["releaseState"]
                snap["recoveredFromSealedDelivery"] = True
                snap["result"] = recovered
                snap["finishedAt"] = snap.get("finishedAt") or datetime.now().isoformat(timespec="seconds")
                if snap.get("jobId"):
                    self._persist(str(snap["jobId"]), snap)
                return snap
        snap = dict(snap)
        snap["status"] = "interrupted"
        snap["jobStatus"] = "interrupted"
        snap["releaseState"] = "rejected"
        snap["error"] = f"Worker PID {pid} is no longer alive; persisted job marked interrupted."
        snap["finishedAt"] = snap.get("finishedAt") or datetime.now().isoformat(timespec="seconds")
        if snap.get("jobId"):
            self._persist(str(snap["jobId"]), snap)
        return snap

    def _read_request_index_locked(self, request_id: str) -> dict[str, Any] | None:
        """Read request index from in-memory map or disk while holding self._lock."""
        idx_path = self._request_index_path(request_id)
        if idx_path is not None and idx_path.is_file():
            try:
                loaded = json.loads(idx_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    self._request_index[request_id] = loaded
                    return loaded
            except (OSError, ValueError):
                pass
        cached = self._request_index.get(request_id)
        return dict(cached) if isinstance(cached, dict) else None

    def _snapshot_locked(self, job_id: str) -> dict[str, Any]:
        """Non-reentrant-lock-safe job snapshot/reconciliation helper. Caller MUST hold self._lock."""
        job = self._jobs.get(job_id)
        if job is not None:
            return {k: v for k, v in job.items() if k != "event"}
        disk_file = _safe_job_file(self._state_dir, job_id) if self._state_dir is not None else None
        if disk_file is not None and disk_file.is_file():
            loaded = json.loads(disk_file.read_text(encoding="utf-8-sig"))
            return self._reconcile_persisted_snapshot(loaded)
        raise KeyError(f"Unknown job_id: {job_id}")

    def _spawn_runner(self, job_id: str, ev: threading.Event, fn: Callable[[], Any]) -> None:
        """Start the background worker thread AFTER releasing self._lock and persisting index."""
        def runner() -> None:
            try:
                res = fn()
                if isinstance(res, dict) and res.get("reviewIncomplete"):
                    raise RuntimeError(res.get("reason") or "Review ended without a receipt")
                rel = self._extract_release_state(res)
                with self._lock:
                    self._jobs[job_id]["status"] = "succeeded"
                    self._jobs[job_id]["jobStatus"] = "succeeded"
                    self._jobs[job_id]["releaseState"] = rel
                    self._jobs[job_id]["result"] = res
                    self._jobs[job_id]["finishedAt"] = datetime.now().isoformat(timespec="seconds")
                    snap_done = {k: v for k, v in self._jobs[job_id].items() if k != "event"}
                self._persist(job_id, snap_done)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._jobs[job_id]["status"] = "failed"
                    self._jobs[job_id]["jobStatus"] = "failed"
                    self._jobs[job_id]["releaseState"] = "rejected"
                    self._jobs[job_id]["error"] = f"{type(exc).__name__}: {exc}"
                    self._jobs[job_id]["traceback"] = traceback.format_exc(limit=8)
                    self._jobs[job_id]["finishedAt"] = datetime.now().isoformat(timespec="seconds")
                    snap_err = {k: v for k, v in self._jobs[job_id].items() if k != "event"}
                self._persist(job_id, snap_err)
            finally:
                ev.set()

        t = threading.Thread(target=runner, name=f"cad-job-{job_id}", daemon=True)
        t.start()

    def claim_or_start_request(
        self,
        kind: str,
        fn_factory: Callable[[str, int, str | None], Callable[[], Any]],
        *,
        request_id: str | None = None,
        request_digest: str | None = None,
        retry_failed: bool = False,
        target_meta_factory: Callable[[str, int, str | None], dict[str, Any]] | None = None,
    ) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None, bool]:
        """Atomically replay, reject conflict, or claim a new / controlled-retry job across threads AND processes (F3, F18)."""
        attempt_count = 1
        previous_job_id: str | None = None
        # Acquire cross-process request lock FIRST (outside self._lock) to prevent blocking unrelated requests.
        with self._request_file_lock(request_id if (request_id and request_digest) else None):
            with self._lock:
                if request_id and request_digest:
                    idx = self._read_request_index_locked(request_id)
                    if idx is not None:
                        stored_digest = str(idx.get("requestDigest") or "")
                        existing_job_id = str(idx.get("jobId") or "")
                        if stored_digest and stored_digest != request_digest:
                            return None, None, {
                                "conflict": True,
                                "requestId": request_id,
                                "existingJobId": existing_job_id or None,
                                "releaseState": "rejected",
                                "published": False,
                                "reason": "Idempotency conflict: request_id already bound to different candidate, inputs, authorization, or destination.",
                            }, False
                        if existing_job_id:
                            try:
                                existing_snap = self._snapshot_locked(existing_job_id)
                            except KeyError:
                                existing_snap = None
                            if existing_snap is not None:
                                if retry_failed and existing_snap.get("status") in ("failed", "interrupted"):
                                    previous_job_id = existing_job_id
                                    attempt_count = int(idx.get("attemptCount") or existing_snap.get("attemptCount") or 1) + 1
                                else:
                                    return (
                                        existing_job_id,
                                        {**existing_snap, "idempotentReplay": True, "requestId": request_id},
                                        None,
                                        True,
                                    )

                job_id = uuid.uuid4().hex[:12]
                ev = threading.Event()
                target_meta = target_meta_factory(job_id, attempt_count, previous_job_id) if target_meta_factory else {}
                record = {
                    "jobId": job_id,
                    "kind": kind,
                    "pid": os.getpid(),
                    "requestId": request_id,
                    "requestDigest": request_digest,
                    "attemptCount": attempt_count,
                    "previousJobId": previous_job_id,
                    "targetMeta": target_meta or {},
                    "status": "running",
                    "jobStatus": "running",
                    "releaseState": None,
                    "startedAt": datetime.now().isoformat(timespec="seconds"),
                    "result": None,
                    "error": None,
                    "event": ev,
                }
                prev_mem_idx = self._request_index.get(request_id) if request_id else None
                idx_path = self._request_index_path(request_id) if (request_id and request_digest) else None
                prev_disk_idx_bytes: bytes | None = None
                if idx_path is not None and idx_path.is_file():
                    try:
                        prev_disk_idx_bytes = idx_path.read_bytes()
                    except OSError:
                        prev_disk_idx_bytes = None
                job_file: Path | None = None
                idx_written = False
                self._jobs[job_id] = record
                snap = {k: v for k, v in record.items() if k != "event"}
                try:
                    # Build runner callable BEFORE disk writes so factory failures never touch job/index files
                    fn = fn_factory(job_id, attempt_count, previous_job_id)
                    job_file = self._persist_required(job_id, snap)
                    if request_id and request_digest:
                        idx_payload = {
                            "requestId": request_id,
                            "requestDigest": request_digest,
                            "jobId": job_id,
                            "kind": kind,
                            "attemptCount": attempt_count,
                            "previousJobId": previous_job_id,
                        }
                        if idx_path is not None:
                            atomic_write_json(idx_path, idx_payload)
                            idx_written = True
                        self._request_index[request_id] = idx_payload
                except Exception:
                    # F18: Roll back memory, orphan job file, AND request index file on disk; never spawn runner!
                    self._jobs.pop(job_id, None)
                    if request_id:
                        if prev_mem_idx is None:
                            self._request_index.pop(request_id, None)
                        else:
                            self._request_index[request_id] = prev_mem_idx
                    if idx_written and idx_path is not None:
                        try:
                            if prev_disk_idx_bytes is not None:
                                tmp_rb = idx_path.with_name(f"{idx_path.name}.{uuid.uuid4().hex[:8]}.rb.tmp")
                                tmp_rb.write_bytes(prev_disk_idx_bytes)
                                os.replace(tmp_rb, idx_path)
                            else:
                                idx_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                    if job_file is not None:
                        try:
                            job_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                    raise

        self._spawn_runner(job_id, ev, fn)
        return job_id, None, None, False

    def lookup_request(self, request_id: str, request_digest: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Look up an existing request_id. Returns (replay_snapshot, conflict_payload)."""
        with self._lock:
            idx = self._read_request_index_locked(request_id)
            if idx is None:
                return None, None
            stored_digest = str(idx.get("requestDigest") or "")
            existing_job_id = str(idx.get("jobId") or "")
            if stored_digest and stored_digest != request_digest:
                return None, {
                    "conflict": True,
                    "requestId": request_id,
                    "existingJobId": existing_job_id or None,
                    "releaseState": "rejected",
                    "published": False,
                    "reason": "Idempotency conflict: request_id already bound to different candidate, inputs, authorization, or destination.",
                }
            if existing_job_id:
                try:
                    snap = self._snapshot_locked(existing_job_id)
                    return {**snap, "idempotentReplay": True, "requestId": request_id}, None
                except KeyError:
                    pass
            return None, None

    @staticmethod
    def _extract_release_state(res: Any) -> str | None:
        if not isinstance(res, dict):
            return None
        if res.get("releaseState"):
            return str(res["releaseState"])
        summary = res.get("reviewSummary")
        if isinstance(summary, dict) and summary.get("releaseState"):
            return str(summary["releaseState"])
        return None

    def start(
        self,
        kind: str,
        fn: Any,
        *,
        request_id: str | None = None,
        request_digest: str | None = None,
        target_meta: dict[str, Any] | None = None,
    ) -> tuple[str, threading.Event]:
        job_id = uuid.uuid4().hex[:12]
        ev = threading.Event()
        record = {
            "jobId": job_id,
            "kind": kind,
            "pid": os.getpid(),
            "requestId": request_id,
            "requestDigest": request_digest,
            "attemptCount": 1,
            "previousJobId": None,
            "targetMeta": target_meta or {},
            "status": "running",
            "jobStatus": "running",
            "releaseState": None,
            "startedAt": datetime.now().isoformat(timespec="seconds"),
            "result": None,
            "error": None,
            "event": ev,
        }
        with self._lock:
            self._jobs[job_id] = record
            snap = {k: v for k, v in record.items() if k != "event"}
            self._persist(job_id, snap)
            if request_id and request_digest:
                idx_payload = {
                    "requestId": request_id,
                    "requestDigest": request_digest,
                    "jobId": job_id,
                    "kind": kind,
                    "attemptCount": 1,
                    "previousJobId": None,
                }
                self._request_index[request_id] = idx_payload
                idx_path = self._request_index_path(request_id)
                if idx_path is not None:
                    try:
                        atomic_write_json(idx_path, idx_payload)
                    except OSError:
                        pass
        self._spawn_runner(job_id, ev, fn)
        return job_id, ev

    def wait_and_snapshot(self, job_id: str, wait_seconds: float) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return self._snapshot_locked(job_id)
            ev: threading.Event = job["event"]

        if wait_seconds > 0:
            ev.wait(timeout=wait_seconds)

        with self._lock:
            return self._snapshot_locked(job_id)
