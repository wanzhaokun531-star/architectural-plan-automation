"""Complete reviewEquivalenceKey conditional reuse verification and structured timing/host-exit telemetry (P1-2)."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from typing import Any

from plan_runtime_identity import digest, read, read_machine, release_files


EQUIVALENCE_CONTRACT = "plan.review-equivalence.v1"
TELEMETRY_CONTRACT = "plan.review-telemetry.v1"


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest().upper()


def _safe_file_digest(path: Path) -> str | None:
    try:
        if path.is_file():
            return digest(path)
    except OSError:
        return None
    return None


def survey_input_digests(survey: Path | str) -> dict[str, Any]:
    """Fingerprint the exact survey and the neighbouring native LIST files used for opening classification."""
    survey = Path(survey)
    folder = survey.parent
    receipt = folder / "receipt.json"
    binding = {"survey": _safe_file_digest(survey), "receipt": _safe_file_digest(receipt), "nativeLists": {}}
    if binding["receipt"]:
        products = read(receipt)["products"]
        expected = {name for name in products if Path(name).name == name and name.lower().startswith("list-")
                    and name.lower().endswith(".txt")}
    else:
        expected = set()
    names = expected | {p.name for p in folder.glob("list-*.txt")}
    binding["nativeLists"] = {name: _safe_file_digest(folder / name) for name in sorted(names)}
    return binding


def collect_external_evidence_digests(basis: dict[str, Any], basis_dir: Path | None) -> dict[str, str]:
    """Collect real on-disk SHA-256 digests of every external document referenced by basis and p0-evidence."""
    digests: dict[str, str] = {}
    if basis_dir is None or not isinstance(basis, dict):
        return digests

    def record(key: str, raw_path: Any, base: Path) -> Path | None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            return None
        p = Path(raw_path.strip())
        resolved = p if p.is_absolute() else (base / p).resolve()
        sha = _safe_file_digest(resolved)
        digests[key] = sha if sha is not None else "MISSING"
        return resolved if sha is not None else None

    def referenced_records(node, prefix, base):
        if isinstance(node, list):
            for idx, child in enumerate(node):
                referenced_records(child, f"{prefix}.{idx}", base)
        if isinstance(node, dict):
            for name, child in node.items():
                key = f"{prefix}.{name}"
                if name in {"recordFile", "modelFile", "measurementFile", "reportFile", "evidenceFile",
                            "sourceFile", "documentPath"} or (name == "path" and node.get("sha256")):
                    record(key, child, base)
                elif name in {"reference", "evidenceRef"} and isinstance(child, str):
                    from p0_evidence_verifier import parse_reference_spec
                    target, _ = parse_reference_spec(child)
                    if target:
                        record(key, target, base)
                elif isinstance(child, (dict, list)):
                    referenced_records(child, key, base)

    referenced_records(basis, "basis", basis_dir)

    # 1. p0Evidence + its own referenced files
    p0_ref = basis.get("p0Evidence")
    if isinstance(p0_ref, dict) and p0_ref.get("path"):
        ev_path = record("p0Evidence", p0_ref["path"], basis_dir)
        if ev_path is not None:
            try:
                ev = read(ev_path)
            except (OSError, ValueError):
                ev = {}
            ev_dir = ev_path.parent
            if isinstance(ev, dict):
                referenced_records(ev, "p0", ev_dir)
                for section in ("noKitchens", "noWetAreas"):
                    c = ev.get(section)
                    if isinstance(c, dict) and c.get("recordFile"):
                        record(f"p0.{section}", c["recordFile"], ev_dir)
                for h, fact in sorted((ev.get("otherKitchenLayerFixtures") or {}).items()):
                    if isinstance(fact, dict) and fact.get("recordFile"):
                        record(f"p0.fixture.{h}", fact["recordFile"], ev_dir)
                for idx, item in enumerate([*(ev.get("datums") or ()), *(ev.get("nonFinishDatums") or ())]):
                    if isinstance(item, dict):
                        for k in ("recordFile", "modelFile", "measurementFile"):
                            if item.get(k):
                                record(f"p0.datum.{idx}.{k}", item[k], ev_dir)
                for idx, item in enumerate(ev.get("bathroomExhaust") or ()):
                    if isinstance(item, dict) and item.get("recordFile"):
                        record(f"p0.bathroomExhaust.{idx}", item["recordFile"], ev_dir)
                for idx, cf in enumerate(ev.get("confirmationFiles") or ()):
                    raw_cf = cf.get("path") if isinstance(cf, dict) else cf
                    record(f"p0.confirmationFile.{idx}", raw_cf, ev_dir)
                if isinstance(ev.get("skpEnvelopeReport"), dict) and ev["skpEnvelopeReport"].get("path"):
                    record("p0.skpEnvelopeReport", ev["skpEnvelopeReport"]["path"], ev_dir)

    # 2. Basis-level confirmation, titleblock identity, pendingAuthorization, SKP files
    depth = basis.get("constructionDepth") or {}
    if isinstance(depth, dict):
        pid = depth.get("projectIdentity") or {}
        if isinstance(pid, dict) and pid.get("recordFile"):
            record("depth.projectIdentity", pid["recordFile"], basis_dir)
        skp = depth.get("skpReference") or {}
        if isinstance(skp, dict) and skp.get("reportFile"):
            record("depth.skpReference", skp["reportFile"], basis_dir)
    for key_prefix, auth in (
        ("basis.pendingAuthorization", basis.get("pendingAuthorization")),
        ("depth.pendingAuthorization", depth.get("pendingAuthorization") if isinstance(depth, dict) else None),
    ):
        if isinstance(auth, dict) and auth.get("recordFile"):
            record(key_prefix, auth["recordFile"], basis_dir)
    return digests


def collect_font_and_plot_digests(skill_root: Path, workspace: Path | None = None) -> dict[str, str]:
    """Hash font files and plot configuration resources governing paper output."""
    digests: dict[str, str] = {}
    skill_root = Path(skill_root).resolve()
    for rel_dir in ("assets/annotation-template", "assets/plot-styles"):
        folder = skill_root / rel_dir
        if folder.is_dir():
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    digests[f"skill:{path.relative_to(skill_root).as_posix()}"] = digest(path)
    if workspace is not None:
        machine = Path(workspace) / "host/machine.json"
        if machine.is_file():
            try:
                cfg = read_machine(machine)
            except (OSError, ValueError):
                cfg = {}
            fonts = cfg.get("fonts") if isinstance(cfg, dict) else None
            if isinstance(fonts, dict):
                for fname, fpath in sorted(fonts.items()):
                    if isinstance(fpath, str) and fpath:
                        sha = _safe_file_digest(Path(fpath))
                        digests[f"font:{fname}"] = sha if sha is not None else "MISSING"
    return digests


def compute_review_equivalence_key(
    skill_root: Path | str,
    source: Path | str,
    drawing: Path | str,
    basis_path: Path | str,
    *,
    basis_directory: Path | str | None = None,
    final: bool = True,
    strict: bool = True,
    ac_plot_check: bool = False,
    layouts: list[str] | tuple[str, ...] = (),
    workspace: Path | str | None = None,
    source_survey: Path | str | None = None,
) -> dict[str, Any]:
    """Compute a complete, tamper-evident reviewEquivalenceKey covering all gate code, inputs, and resources."""
    skill = Path(skill_root).resolve()
    rel_map = release_files(skill)
    release_digest = _canonical_sha256(rel_map)

    basis_p = Path(basis_path).resolve()
    b_dir = Path(basis_directory).resolve() if basis_directory else basis_p.parent
    try:
        basis_data = read(basis_p)
    except (OSError, ValueError):
        basis_data = {}

    external = collect_external_evidence_digests(basis_data, b_dir)
    if source_survey is None and basis_data.get("sourceSurvey"):
        source_survey = b_dir / basis_data["sourceSurvey"]
    from p0_skp_guard import project_skp_candidates
    source_dir = Path(source).resolve().parent
    skp_files = {p.relative_to(source_dir).as_posix(): digest(p) for p in project_skp_candidates(Path(source).resolve())}
    fonts_and_plot = collect_font_and_plot_digests(skill, Path(workspace) if workspace else None)
    eff_layouts = list(layouts) if layouts else list(basis_data.get("layouts") or ())

    manifest = {
        "contract": EQUIVALENCE_CONTRACT,
        "releaseFilesDigest": release_digest,
        "releaseFileCount": len(rel_map),
        "sourceSHA256": digest(source),
        "drawingSHA256": digest(drawing),
        "basisSHA256": digest(basis_p),
        "externalEvidenceDigests": external,
        "adjacentProjectModels": skp_files,
        "sourceSurvey": survey_input_digests(source_survey) if source_survey is not None else None,
        "fontAndPlotDigests": fonts_and_plot,
        "machineSHA256": _safe_file_digest(Path(workspace) / "host/machine.json") if workspace else None,
        "modeScope": {
            "final": bool(final),
            "strict": bool(strict),
            "acPlotCheck": bool(ac_plot_check),
            "layouts": eff_layouts,
        },
    }
    key = _canonical_sha256(manifest)
    return {
        "reviewEquivalenceKey": key,
        "equivalenceManifest": manifest,
    }


OUTER_FILES = ("outer-dims-independent.json", "witness-starts.json")


ACCOUNTING_FILE = "source-accounting.json"


def verify_source_accounting(audit_dir, review, *, required=False):
    """Check the same P0 receipt before sealing, publishing, reusing or recovering."""
    root = Path(audit_dir)
    hashes = review.get("evidenceDigests") or {}
    receipt = root / ACCOUNTING_FILE
    p0_file = root / "p0-independent.json"
    p0 = read(p0_file) if p0_file.is_file() else {}
    if not (required or ACCOUNTING_FILE in hashes or 'sourceAccountingSHA256' in p0 or receipt.exists()):
        return ()
    accounting = read(receipt)
    if (accounting.get("verified") is not True or accounting.get("issues") != [] or not accounting.get("ledger")
            or accounting.get("rootSourceSHA256") != review["sourceSHA256"]
            or accounting.get("drawingSHA256") != review["drawingSHA256"]
            or not p0.get("sourceAccountingSHA256")
            or digest(receipt) != p0["sourceAccountingSHA256"]
            or hashes.get(ACCOUNTING_FILE) != p0["sourceAccountingSHA256"]
            or digest(p0_file) != hashes.get("p0-independent.json")):
        raise ValueError("缺根图去向核账或回执与本次终核不符")
    return (ACCOUNTING_FILE,)


def verify_outer_evidence(audit_dir, review):
    """One check for sealing, reuse, publication and recovery of promoted files."""
    root = Path(audit_dir)
    hashes = review.get("evidenceDigests") or {}
    scoped = review.get("outerDimensionsRequired") or (review.get("scope") or {}).get("dimensions")
    if not scoped and not any(k in hashes or (root / k).is_file() for k in OUTER_FILES):
        return ()
    for name in OUTER_FILES:
        if not hashes.get(name) or _safe_file_digest(root / name) != hashes[name]:
            raise ValueError("外围专项凭据缺失或指纹不符 " + name)
    outer, measured = (read(root / name) for name in OUTER_FILES)
    if (
        not isinstance(outer, dict)
        or outer.get("verified") is not True
        or not review.get("drawingSHA256")
        or outer.get("drawingSHA256") != review["drawingSHA256"]
        or not isinstance(measured, list)
    ):
        raise ValueError("外围专项凭据未通过或未绑定当前成图")
    expected = {}
    for panel in outer.get("panels", [{"result": outer}]):
        for side in panel["result"]["sides"].values():
            for item in side["paperChains"]:
                handle = item["handle"]
                if (
                    not handle
                    or handle in expected
                    or type(item["stations"]) is not int
                    or item["stations"] < 2
                ):
                    raise ValueError("外围链标识或测站数无效")
                expected[handle] = item["stations"]
    if not expected:
        raise ValueError("外围应核清单为空")
    for item in measured:
        count = expected.pop(item["nativeHandle"], None)
        if (
            not count
            or item["stations"] != count
            or item["missing"]
            or len(item["starts"]) != count
            or not all(type(x) in (int, float) and abs(x - 18) <= 0.15 for x in item["starts"])
        ):
            raise ValueError("外围纸面测站缺失或读数无效")
    if expected:
        raise ValueError("外围实打链数不完整")
    return OUTER_FILES


def build_evidence_digests(audit_dir: Path, review_payload: dict[str, Any]) -> dict[str, str]:
    """Record SHA-256 digests of all specialist review evidence files present in audit_dir."""
    candidates = [
        *OUTER_FILES,
        ACCOUNTING_FILE,
        "p0-independent.json",
        "indoor-ac-check.json",
        "indoor-ac-print.json",
        "construction-depth-check.json",
        "stair-reopen/reused-stair.json",
        "stair-reopen/prior-isolation-host-receipt.json",
        "stair-reopen/prior-isolation-final.json",
        "construction-depth-print.json",
        "plotted-caption-heights.json",
        "walls/storey-wall-height-readback.json",
        "read-0/isolation-final.json",
        "read-0/result.json",
        "after-typography/isolation-final.json",
        "after-typography/result.json",
        "after-font/isolation-final.json",
        "after-font/result.json",
        "read-1/isolation-final.json",
        "read-1/result.json",
        "plots/isolation-final.json",
        "plots/result.json",
    ]
    out: dict[str, str] = {}
    for rel in candidates:
        p = audit_dir / rel
        if p.is_file():
            out[rel] = digest(p)
    return out


def verify_reusable_review_receipt(
    prior_audit_dir: Path | str,
    expected_key: str,
    *,
    expected_drawing_sha: str | None = None,
    require_p0: bool = True,
    require_ac: bool = True,
    require_depth: bool = True,
    require_walls: bool = True,
) -> dict[str, Any]:
    """Verify whether a prior review directory is 100% equivalent and all delivery + specialist evidence files are intact."""
    audit = Path(prior_audit_dir)
    review_path = audit / "review.json"
    problems: list[str] = []
    verified: dict[str, str] = {}

    if not review_path.is_file():
        return {"reusable": False, "reason": "缺少历史 review.json", "missingOrInvalid": ["review.json"], "verifiedArtifacts": {}}

    try:
        review = read(review_path)
    except (OSError, ValueError) as exc:
        return {"reusable": False, "reason": f"历史 review.json 损坏：{exc}", "missingOrInvalid": ["review.json"], "verifiedArtifacts": {}}

    if review.get("verified") is not True or review.get("releaseState") not in ("all_passed", "authorized_pending_delivery"):
        problems.append(f"历史复核未通过放行条件（verified={review.get('verified')}, releaseState={review.get('releaseState')}）")

    actual_key = review.get("reviewEquivalenceKey")
    if not actual_key or actual_key != expected_key:
        problems.append("reviewEquivalenceKey 不一致（软件门禁代码、输入依据、字体或复核模式已变更，禁止复用）")

    rec_dwg_sha = review.get("drawingSHA256")
    if expected_drawing_sha and rec_dwg_sha != expected_drawing_sha:
        problems.append("历史回执 drawingSHA256 与当前成图不一致")

    # 1. Verify ALL deliveryFiles exist & match SHA-256
    delivery_files = review.get("deliveryFiles") or []
    if not delivery_files:
        problems.append("历史回执缺少 deliveryFiles 成果清单")
    for item in delivery_files:
        p = Path(str(item.get("path") or ""))
        if not p.is_file():
            p = audit / str(item.get("name") or "")
        exp_sha = str(item.get("sha256") or "").upper()
        if not p.is_file() or not exp_sha or digest(p) != exp_sha:
            problems.append(f"交付成果缺失或指纹损坏：{item.get('name')}")
        else:
            verified[f"delivery:{item.get('name')}"] = exp_sha

    # 2. Verify ALL specialist evidence artifacts exist, parse as JSON, match recorded digest, and match drawingSHA256
    recorded_digests = review.get("evidenceDigests") or {}

    def check_evidence_file(rel: str, *, required: bool, sha_field: str | None = None, explicit_meta: dict | None = None) -> None:
        target = audit / rel
        if explicit_meta and explicit_meta.get("path"):
            cand_p = Path(explicit_meta["path"])
            if cand_p.is_file():
                target = cand_p
        exp_sha = (explicit_meta or {}).get("sha256") or recorded_digests.get(rel)
        if not target.is_file():
            if required or exp_sha:
                problems.append(f"专项凭据缺失：{rel}")
            return
        actual_sha = digest(target)
        if exp_sha and actual_sha != str(exp_sha).upper():
            problems.append(f"专项凭据指纹被篡改：{rel}")
            return
        try:
            payload = read(target)
        except (OSError, ValueError):
            problems.append(f"专项凭据 JSON 损坏：{rel}")
            return
        if sha_field and rec_dwg_sha and isinstance(payload, dict):
            binding = payload.get(sha_field)
            if rel == "p0-independent.json" and binding is None:
                binding = payload.get("outputSHA256")
            if binding != rec_dwg_sha:
                problems.append(f"专项凭据 {rel} 绑定成图指纹不符")
                return
        verified[rel] = actual_sha

    try:
        for name in verify_source_accounting(audit,review):
            verified[name]=recorded_digests[name]
        for name in verify_outer_evidence(audit,review):
            verified[name]=recorded_digests[name]
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        problems.append(f"外围专项凭据无效：{exc}")

    ac_ev = review.get("indoorACEvidence") or {}
    depth_ev = review.get("constructionDepthEvidence") or {}

    check_evidence_file("p0-independent.json", required=require_p0, sha_field="drawingSHA256")
    check_evidence_file("indoor-ac-check.json", required=require_ac or ("check" in ac_ev), sha_field="drawingSHA256", explicit_meta=ac_ev.get("check"))
    check_evidence_file("indoor-ac-print.json", required=bool("print" in ac_ev), sha_field="drawingSHA256", explicit_meta=ac_ev.get("print"))
    check_evidence_file("construction-depth-check.json", required=require_depth or ("check" in depth_ev), sha_field="drawingSHA256", explicit_meta=depth_ev.get("check"))
    check_evidence_file("construction-depth-print.json", required=bool("print" in depth_ev), sha_field="drawingSHA256", explicit_meta=depth_ev.get("print"))
    check_evidence_file("plotted-caption-heights.json", required=bool("plotted-caption-heights.json" in recorded_digests))
    check_evidence_file("walls/storey-wall-height-readback.json", required=require_walls, sha_field="outputSHA256")

    return {
        "reusable": not problems,
        "reason": "等价指纹与全部交付物/专项凭据均闭环通过" if not problems else "；".join(problems),
        "missingOrInvalid": problems,
        "verifiedArtifacts": verified,
    }


class TimingTracker:
    """Record phase-by-phase wall-clock durations and persist timing-breakdown.json."""

    def __init__(self) -> None:
        self._t0 = time.perf_counter()
        self._started_iso = datetime.now().isoformat(timespec="seconds")
        self._phases: list[dict[str, Any]] = []

    @contextmanager
    def phase(self, name: str):
        t_start = time.perf_counter()
        iso_start = datetime.now().isoformat(timespec="seconds")
        status = "ok"
        try:
            yield
        except Exception:
            status = "error"
            raise
        finally:
            elapsed = round(time.perf_counter() - t_start, 3)
            self._phases.append({
                "phase": name,
                "status": status,
                "elapsedSec": elapsed,
                "startedAt": iso_start,
                "finishedAt": datetime.now().isoformat(timespec="seconds"),
            })

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": TELEMETRY_CONTRACT,
            "startedAt": self._started_iso,
            "finishedAt": datetime.now().isoformat(timespec="seconds"),
            "totalElapsedSec": round(time.perf_counter() - self._t0, 3),
            "phases": list(self._phases),
        }

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path


def collect_host_exit_events(audit_dir: Path, extra_events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Scan isolation-final.json receipts under audit_dir and aggregate CAD exit / AV telemetry."""
    events: list[dict[str, Any]] = list(extra_events or ())
    summary = {"totalHostRuns": 0, "normalExits": 0, "av0xC0000005": 0, "exit70Popup": 0, "otherNonZero": 0}
    if audit_dir.is_dir():
        recorded = set()
        files = sorted(audit_dir.rglob("*-rejected-*.json")) + sorted(audit_dir.rglob("isolation-final.json"))
        for iso_file in files:
            rejected = iso_file.name != "isolation-final.json"
            try:
                receipt = read(iso_file)
                data = receipt["shutdown"] if rejected else receipt
                if rejected and (data.get("contract") != "stage1.isolated-host-final.v1"
                                 or not data.get("nonce") or receipt["launch"]["nonce"] != data["nonce"]
                                 or receipt["launch"]["processId"] != data["processId"]):
                    continue
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            key = (data.get("nonce"), data.get("processId"))
            if all(key) and key in recorded:
                continue
            recorded.add(key)
            code = data.get("workerExitCode")
            phase_label = (iso_file.relative_to(audit_dir).as_posix().split("-rejected-")[0]
                           if rejected else iso_file.parent.relative_to(audit_dir).as_posix())
            kind = "normal"
            if code in (0xC0000005, -1073741819):
                kind = "access_violation_0xC0000005"
                summary["av0xC0000005"] += 1
            elif code == 70:
                kind = "exit_70"
                summary["exit70Popup"] += 1
            elif code == 0:
                summary["normalExits"] += 1
            else:
                kind = "non_zero_exit"
                summary["otherNonZero"] += 1
            summary["totalHostRuns"] += 1
            event = {
                "phase": phase_label,
                "processId": data.get("processId"),
                "exitCode": code,
                "eventKind": kind,
                "forcedTermination": data.get("forcedTermination"),
                "timedOut": data.get("timedOut"),
                "receipt": str(iso_file),
            }
            if rejected:
                event["attempt"] = receipt.get("attempt")
            if data.get("recorded"):
                event["recorded"] = data["recorded"]
            events.append(event)
        # Rejected attempts and successes are stored in different directories.
        # Host timestamps give their actual order; legacy receipts may lack one.
        if events and all(event.get("recorded") for event in events):
            try:
                events = sorted(events, key=lambda event: datetime.fromisoformat(event["recorded"]).timestamp())
            except (TypeError, ValueError, OverflowError):
                pass
        else:
            events.sort(key=lambda event: (str(event.get("phase", "")),
                                          event.get("attempt") if isinstance(event.get("attempt"), int) else float('inf')))
    return {
        "contract": TELEMETRY_CONTRACT,
        "summary": summary,
        "events": events,
    }


def write_host_exit_events(audit_dir: Path, extra_events: list[dict[str, Any]] | None = None) -> Path:
    payload = collect_host_exit_events(audit_dir, extra_events)
    out = audit_dir / "host-exit-events.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
