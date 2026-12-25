"""Shared three-state formal release admission validator for CLI and MCP publishers."""
from __future__ import annotations

import hashlib
import csv
import json
import tempfile
import shutil
from pathlib import Path
from typing import Any

RELEASE_STATES = ("all_passed", "authorized_pending_delivery", "rejected")
COMPLETION_CONTRACT = "plan.completed-final-review.v1"


def verify_merged_print(pdf, plot_dir, layouts):
    """Compare the published PDF against the ordered single-layout prints bound to the reviewed DWG."""
    import pymupdf
    try:
        with pymupdf.open(pdf) as merged:
            if len(merged) != len(layouts):
                raise ValueError("合订实打 PDF 的页数与冻结图幅数量不同")
            for index, page in enumerate(merged):
                with pymupdf.open(Path(plot_dir) / f"sheet-{index+1}.pdf") as sheet:
                    if (len(sheet) != 1 or page.rect != sheet[0].rect or not sheet[0].get_drawings()
                            or page.get_pixmap().samples != sheet[0].get_pixmap().samples):
                        raise ValueError("合订实打 PDF 与原生分幅不符：" + str(layouts[index]))
    except RuntimeError as exc:
        raise ValueError("无法读取同版实打 PDF") from exc


def protect_candidate_path(path):
    target = Path(path).resolve()
    if any(parent.name == "交付" or (parent / "review-completed.json").is_file()
           for parent in (target, *target.parents)):
        raise ValueError("候选与作业文件必须位于正式交付目录之外：" + str(target))


def seal_final_review(audit_dir, source, drawing, basis, *, allow_review_repair=False):
    """Record a successful return from this specific final audit after its release lock was checked."""
    from plan_runtime_identity import write_new
    audit = Path(audit_dir)
    review_file = audit / "review.json"
    data = _read_json(review_file)
    if data.get("auditScope") != "full-final" or data.get("releaseState") not in RELEASE_STATES[:2]:
        raise ValueError("仅已准入的完整终核可以封存")
    if data["sourceSHA256"] != _sha256_file(Path(source)) or data["basisSHA256"] != _sha256_file(Path(basis)):
        raise ValueError("作业原图或冻结依据在复核后发生变化")
    if not allow_review_repair or Path(drawing).resolve() == Path(data["drawing"]).resolve():
        if data["drawingSHA256"] != _sha256_file(Path(drawing)):
            raise ValueError("正式终核未绑定指定候选的 SHA-256")
    elif Path(data["inputDrawing"]).resolve() != Path(drawing).resolve():
        raise ValueError("终核修正不属于本次输入候选")
    from plan_review_equivalence import verify_outer_evidence
    from plan_review_equivalence import verify_source_accounting
    verify_source_accounting(audit, data, required='sourceGuard' in _read_json(Path(basis)))
    verify_outer_evidence(audit,data)
    seal = {"contract": COMPLETION_CONTRACT, "reviewSHA256": _sha256_file(review_file),
            "drawingSHA256": data["drawingSHA256"], "source": str(Path(source).resolve()),
            "basis": str(Path(basis).resolve())}
    write_new(audit / "review-completed.json", seal)


def _verify_completed_review(review_path, candidate, data):
    from plan_review_equivalence import compute_review_equivalence_key
    seal = _read_json(review_path.with_name("review-completed.json"))
    if (seal.get("contract") != COMPLETION_CONTRACT or seal.get("reviewSHA256") != _sha256_file(review_path)
            or seal.get("drawingSHA256") != data["drawingSHA256"] or data.get("auditScope") != "full-final"):
        raise ValueError("正式终核未完成、范围不符或回执内容发生变化")
    context = data["finalReviewContext"]
    if _sha256_file(Path(seal["source"])) != data["sourceSHA256"] or _sha256_file(Path(seal["basis"])) != data["basisSHA256"]:
        raise ValueError("请求终核时使用的原图或原始复核依据发生变化")
    source, basis = Path(context["source"]), Path(context["basis"])
    layouts = _read_json(basis).get("layouts")
    if not layouts or data.get("layouts") != layouts or data.get("independentP0") != "passed":
        raise ValueError("完整图幅或独立 P0 依据未验证")
    survey = Path(context["sourceSurvey"])
    fresh = compute_review_equivalence_key(Path(__file__).resolve().parents[1], source, candidate, basis,
        basis_directory=context["basisDirectory"], workspace=context["workspace"], layouts=layouts, source_survey=survey)
    if (data.get("reviewEquivalenceKey") != fresh["reviewEquivalenceKey"]
            or data.get("equivalenceManifest") != fresh["equivalenceManifest"]
            or data["sourceSHA256"] != fresh["equivalenceManifest"]["sourceSHA256"]
            or data["basisSHA256"] != fresh["equivalenceManifest"]["basisSHA256"]):
        raise ValueError("源图、复核依据、资源或审核代码与该次终核不再等价")
    survey_inputs = fresh["equivalenceManifest"]["sourceSurvey"]
    survey_receipt = _read_json(survey.parent / "receipt.json")
    p0 = _read_json(review_path.parent / "p0-independent.json")
    from plan_review_equivalence import verify_source_accounting
    verify_source_accounting(review_path.parent, data, required='sourceGuard' in _read_json(basis))
    if (context.get("surveyInputs") != survey_inputs or not survey_inputs["survey"] or not survey_inputs["receipt"]
            or p0.get("surveySHA256") != survey_inputs["survey"] or survey_receipt.get("mode") != "survey"
            or survey_receipt.get("sourceSHA256") != data["sourceSHA256"]
            or survey_receipt["products"].get(survey.name) != survey_inputs["survey"]):
        raise ValueError("原图体检、独立 P0 或原始 LIST 依据与实际终核输入不符")
    for name, checksum in survey_inputs["nativeLists"].items():
        if name in survey_receipt["products"] and (not checksum or checksum != survey_receipt["products"][name]):
            raise ValueError("原生 LIST 指纹不符 " + name)
    from plan_review_equivalence import verify_outer_evidence
    verify_outer_evidence(review_path.parent,data)
    digests = data.get("evidenceDigests") or {}
    for rel in ("p0-independent.json", "read-0/isolation-final.json", "plots/isolation-final.json",
                "plots/result.json", "walls/storey-wall-height-readback.json"):
        if not digests.get(rel):
            raise ValueError("缺少正式终核证据指纹 " + rel)
    # If repair-on-review ran, require the final post-repair readback capture to be bound in digests too.
    active_capture = "read-0"
    for repair_cap in ("read-1", "after-font", "after-typography"):
        if (review_path.parent / repair_cap).is_dir():
            if not digests.get(f"{repair_cap}/isolation-final.json") or not digests.get(f"{repair_cap}/result.json"):
                raise ValueError(f"修复后终读回目录 {repair_cap} 未绑定完整隔离与结果指纹")
            if active_capture == "read-0":
                active_capture = repair_cap
    if not digests.get(f"{active_capture}/result.json") and (review_path.parent / active_capture / "result.json").is_file():
        raise ValueError(f"最终读回目录 {active_capture} 缺少 result.json 证据指纹")
    for rel, checksum in digests.items():
        if _sha256_file(review_path.parent / rel) != checksum:
            raise ValueError("正式终核证据发生变化 " + rel)
    if digests.get(f"{active_capture}/result.json"):
        cap_res = _read_json(review_path.parent / active_capture / "result.json")
        if cap_res.get("sourceSHA256") != data["drawingSHA256"]:
            raise ValueError(f"最终读回 {active_capture}/result.json 与终图指纹不一致")
        cap_model = review_path.parent / active_capture / "model.jsonl"
        if cap_model.is_file() and cap_res.get("products", {}).get("model.jsonl") != _sha256_file(cap_model):
            raise ValueError(f"最终读回 {active_capture}/model.jsonl 与 result.json 指纹不一致")
    sessions = set()
    iso_rels = [rel for rel in digests if rel.endswith("/isolation-final.json")]
    for rel in iso_rels:
        host = _read_json(review_path.parent / rel)
        if (host.get("workerCreated") is not True or host.get("workerExited") is not True or host.get("workerExitCode") != 0
                or host.get("forcedTermination") is not False or host.get("timedOut") is not False
                or host.get("stillRunningOwnedWorker") is True
                or host.get("inputDesktopChanged") is True
                or int(host.get("workerForegroundEvents") or 0) > 0
                or int(host.get("workerUserDesktopShowEvents") or 0) > 0
                or bool(host.get("supervisorErrors"))):
            raise ValueError("终核宿主未正常退出或触发隔离红线 " + rel)
        if not host.get("nonce") or host["nonce"] in sessions:
            raise ValueError("终图读回和打印缺少独立会话身份")
        sessions.add(host["nonce"])
    walls = _read_json(review_path.parent / "walls/storey-wall-height-readback.json")
    if (walls.get("verified") is not True or walls.get("savedReopened") is not True
            or bool(walls.get("unresolved"))
            or walls.get("sourceSHA256") != data["sourceSHA256"]
            or walls.get("outputSHA256") != data["drawingSHA256"]):
        raise ValueError("终图逐墙复核不完整")
    plots = _read_json(review_path.parent / "plots/result.json")
    if plots.get("layouts") != layouts or plots.get("sourceSHA256") != data["drawingSHA256"]:
        raise ValueError("同版实打回执与当前候选或图幅不一致")
    products = data["formalArtifacts"]
    if (products.get("drawingSHA256") != data["drawingSHA256"] or products.get("layouts") != layouts
            or products.get("plotReceiptSHA256") != digests["plots/result.json"]):
        raise ValueError("合订 PDF 和核对单未绑定本次终图及完整图幅")
    for idx in range(len(layouts)):
        sheet = f"sheet-{idx+1}.pdf"
        if _sha256_file(review_path.parent / "plots" / sheet) != plots["products"].get(sheet):
            raise ValueError("独立打印的分幅 PDF 与实打回执不符 " + sheet)
    for role, suffix in (("mergedPDF", ".pdf"), ("checklist", ".txt")):
        product = products[role]
        entry = next((entry for entry in data["deliveryFiles"] if entry["name"] == product["name"]
                      and entry["sha256"] == product["sha256"]), None)
        if Path(product["name"]).suffix.lower() != suffix or entry is None:
            raise ValueError("交付清单与该次终核生成的成果不符 " + role)
        if role == "mergedPDF":
            verify_merged_print(entry["path"], review_path.parent / "plots", layouts)
        else:
            text = Path(entry["path"]).read_text(encoding="utf-8-sig").splitlines()
            declared = [line.split()[-1] for line in text if line.split()[:3] == ["最终", "DWG", "SHA256"]]
            if declared != [data["drawingSHA256"]]:
                raise ValueError("核对单正文没有唯一标明本次终版 DWG 指纹")

NON_WAIVABLE_CHECK_PREFIXES = (
    "p0-component-",
    "p0-source-",
    "p0-evidence-",
    "p0-design-decision-",
    "p0-opening-",
    "p0-hole-",
    "p0-datum-",
    "p0-axis-",
    "bottom-strip-fixed-text",
    "column-non-native",
    "column-native-type",
    "column-dim-without-native-column",
    "missing-specialized-evidence",
    "review-error",
)

NON_WAIVABLE_PENDING_TOKENS = (
    "omitted-confirmed-column",
    "confirmed-component-missing",
    "fixed-text-modified",
    "template-text-modified",
    "evidence-broken",
    "specialized-evidence-missing",
    "已确认构件漏做",
    "固定正文改写",
    "证据失联",
    "专项凭据缺失",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _read_json(path: Path) -> Any:
    return json.loads(path.read_bytes().decode("utf-8-sig"))


def _is_non_waivable_pending_item(item: dict[str, Any]) -> bool:
    if not isinstance(item, dict):
        return True
    if item.get("waivable") is False or item.get("nonWaivable") is True:
        return True
    fields = [
        str(item.get("check") or "").strip(),
        str(item.get("code") or "").strip(),
        str(item.get("category") or "").strip(),
        str(item.get("reason") or "").strip(),
    ]
    lowered = [f.lower() for f in fields if f]
    for text in lowered:
        if any(text.startswith(prefix) for prefix in NON_WAIVABLE_CHECK_PREFIXES):
            return True
        if any(tok in text for tok in NON_WAIVABLE_PENDING_TOKENS):
            return True
    return False


def resolve_pending_authorization(
    auth: dict[str, Any] | Path | str | None,
    *,
    base_dirs: tuple[Path, ...] = (),
) -> dict[str, Any] | None:
    """Load and normalize a written project pending-delivery authorization."""
    if auth is None:
        return None
    base = None
    if isinstance(auth, (str, Path)):
        p = Path(auth)
        if not p.is_absolute():
            p = next((folder / p for folder in base_dirs if (folder / p).is_file()), p)
        if not p.is_file():
            return {"_invalidReason": f"项目遗留交付授权文件不存在: {p}"}
        data = _read_json(p)
        base = p.parent
    elif isinstance(auth, dict):
        data = dict(auth)
    else:
        return {"_invalidReason": "项目遗留交付授权格式无效"}

    if not isinstance(data, dict):
        return {"_invalidReason": "项目遗留交付授权必须为 JSON 对象"}

    if data.get("recordFile") and not data.get("_recordResolvedPath"):
        raw_rec = Path(str(data["recordFile"]))
        candidates = [raw_rec] if raw_rec.is_absolute() else [d / raw_rec for d in ((base,) if base else ()) + base_dirs]
        resolved = next((c.resolve() for c in candidates if c.is_file()), None)
        if resolved is not None:
            data["_recordResolvedPath"] = str(resolved)
    return data


def _validate_authorization(
    auth: dict[str, Any] | None,
    pending_items: list[dict[str, Any]],
    *,
    expected_source_sha: str | None,
    expected_drawing_sha: str | None,
    base_dirs: tuple[Path, ...] = (),
) -> tuple[bool, str, dict[str, Any]]:
    resolved = resolve_pending_authorization(auth, base_dirs=base_dirs)
    if resolved is None:
        return False, "存在待核遗留项但缺少书面项目授权（pendingAuthorization）", {}
    if resolved.get("_invalidReason"):
        return False, str(resolved["_invalidReason"]), {}

    approver = str(resolved.get("approver") or "").strip()
    basis = str(resolved.get("basis") or resolved.get("reason") or "").strip()
    if not approver or not basis:
        return False, "项目遗留交付授权缺少签署人（approver）或书面依据（basis）", {}

    auth_src = str(resolved.get("sourceSHA256") or "").strip().upper()
    auth_dwg = str(resolved.get("drawingSHA256") or "").strip().upper()
    if not expected_drawing_sha or len(auth_dwg) != 64 or auth_dwg != expected_drawing_sha.upper():
        return False, "项目遗留交付授权未绑定本张终图 drawingSHA256", {}
    if auth_src and expected_source_sha and auth_src != expected_source_sha.upper():
        return False, f"项目遗留交付授权 sourceSHA256 不匹配（期望 {expected_source_sha}，实际 {auth_src}）", {}
    if auth_dwg and expected_drawing_sha and auth_dwg != expected_drawing_sha.upper():
        return False, f"项目遗留交付授权 drawingSHA256 不匹配（期望 {expected_drawing_sha}，实际 {auth_dwg}）", {}

    rec_file = resolved.get("recordFile")
    rec_sha = str(resolved.get("recordSHA256") or "").strip().upper()
    if not rec_file or not rec_sha:
        return False, "项目遗留交付授权须提供签署记录及其 SHA-256", {}
    if rec_file and rec_sha:
        if not rec_file or not rec_sha:
            return False, "项目遗留交付授权的 recordFile 与 recordSHA256 须同时提供", {}
        rec_path_str = resolved.get("_recordResolvedPath")
        rec_path = Path(rec_path_str) if rec_path_str else Path(str(rec_file))
        if not rec_path.is_file():
            return False, f"项目遗留交付授权依据文件不存在: {rec_file}", {}
        actual_rec_sha = _sha256_file(rec_path)
        if actual_rec_sha != rec_sha:
            return False, f"项目遗留交付授权依据文件 SHA-256 不符: {rec_file}", {}

    if "*" in (resolved.get("allowedPendingCodes") or []):
        return False, "项目遗留交付授权不得使用通配符", {}
    allowed_items = resolved.get("allowedPendingItems")
    if not isinstance(allowed_items, list) or not allowed_items:
        return False, "授权须逐项列明 allowedPendingItems 中的对象、类别及原因", {}

    def item_key(item):
        if not isinstance(item, dict):
            return None
        subject = str(item.get("object") or item.get("room") or item.get("handle") or "").strip()
        fields = (str(item.get("floor") if item.get("floor") is not None else "").strip(), subject,
                  str(item.get("handle") or "").strip(), str(item.get("code") or "").strip(),
                  str(item.get("reason") or "").strip())
        if not subject or not fields[3] or not fields[4] or any("*" in s or "?" in s for s in fields):
            return None
        return fields

    missing_subject = [
        i for i in pending_items
        if not isinstance(i, dict) or not str(i.get("object") or i.get("room") or i.get("handle") or "").strip()
    ]
    if missing_subject:
        return False, "最终待核清单存在缺少明确对象标识（object/room/handle）的遗留项，请补填具体对象后再申请逐项授权签发", {}

    allowed_keys = [item_key(i) for i in allowed_items]
    actual_keys = [item_key(i) for i in pending_items]
    if None in allowed_keys or None in actual_keys or sorted(actual_keys) != sorted(allowed_keys):
        return False, "签署的待核对象、楼层、类别及原因与最终清单不一致", {}

    summary = {
        "approver": approver,
        "basis": basis,
        "sourceSHA256": auth_src or None,
        "drawingSHA256": auth_dwg or None,
        "recordFile": str(rec_file) if rec_file else None,
        "recordSHA256": rec_sha or None,
        "allowedPendingItems": allowed_items,
    }
    if "publicationRoot" in resolved:
        root = resolved["publicationRoot"]
        if not isinstance(root, str) or not Path(root).is_absolute():
            return False, "限定签发目录须使用绝对路径", {}
        summary["publicationRoot"] = str(Path(root).resolve())
    return True, "ok", summary


def _verify_pending_csv_binding(
    review_data: dict[str, Any],
    *,
    expected_drawing_sha: str | None,
    require_on_disk: bool,
) -> tuple[bool, str]:
    depth_ev = review_data.get("constructionDepthEvidence") or {}
    pending_csv_meta = depth_ev.get("pendingCSV") if isinstance(depth_ev, dict) else None
    delivery_files = review_data.get("deliveryFiles") or []

    csv_entries: list[dict[str, Any]] = []
    if isinstance(pending_csv_meta, dict) and pending_csv_meta.get("path"):
        csv_entries.append(pending_csv_meta)
    for item in delivery_files:
        if isinstance(item, dict) and str(item.get("name") or item.get("path") or "").lower().endswith(".csv"):
            csv_entries.append(item)

    if not csv_entries:
        return False, "存在待核遗留项但缺少绑定终版 DWG SHA-256 的 P06 遗留清单 CSV"

    if not require_on_disk:
        return True, "ok"

    for entry in csv_entries:
        p = Path(str(entry.get("path") or ""))
        exp_sha = str(entry.get("sha256") or "").strip().upper()
        if not p.is_file():
            continue
        if exp_sha and _sha256_file(p) != exp_sha:
            return False, f"遗留清单 CSV 指纹不符: {p.name}"
        if not exp_sha:
            continue
        expected = []
        for item in review_data.get("pendingItems", []):
            if not isinstance(item, dict):
                continue
            name = " ".join(str(part) for part in (
                f"第{item['floor']}层" if item.get("floor") is not None else "",
                item.get("room") or item.get("object") or item.get("handle") or "") if part
            ) or str(item.get("code") or "待核项")
            code = str(item.get("code") or "待核")
            reason = str(item.get("reason") or "待专业核定")
            expected.append((expected_drawing_sha, name, code, reason))
        with p.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream)
            if next(rows, None) == ["DWG SHA-256", "对象", "类别", "原因"] and sorted(map(tuple, rows)) == sorted(expected):
                return True, "ok"
    return False, "遗留清单 CSV 缺失或未绑定当前终版 DWG SHA-256"


def _verify_specialized_evidence(
    review_data: dict[str, Any],
    review_dir: Path,
    expected_drawing_sha: str,
) -> list[str]:
    missing: list[str] = []

    def check_entry(label: str, entry: Any) -> None:
        if not isinstance(entry, dict) or not entry.get("path") or not entry.get("sha256"):
            missing.append(f"{label}: 缺少路径或 SHA-256")
            return
        p = Path(str(entry["path"]))
        if not p.is_file():
            missing.append(f"{label}: 文件不存在 ({p})")
            return
        actual = _sha256_file(p)
        if actual != str(entry["sha256"]).upper():
            missing.append(f"{label}: SHA-256 不符 ({p.name})")

    ac_ev = review_data.get("indoorACEvidence")
    if isinstance(ac_ev, dict):
        for sub in ("check", "print"):
            if sub in ac_ev:
                check_entry(f"indoorACEvidence.{sub}", ac_ev[sub])

    depth_ev = review_data.get("constructionDepthEvidence")
    if isinstance(depth_ev, dict):
        for sub in ("check", "print", "pendingCSV"):
            if sub in depth_ev:
                check_entry(f"constructionDepthEvidence.{sub}", depth_ev[sub])

    if review_data.get("independentP0") == "passed":
        p0_path = review_dir / "p0-independent.json"
        if not p0_path.is_file():
            missing.append(f"p0-independent.json 缺失 ({p0_path})")
        else:
            p0_data = _read_json(p0_path)
            if p0_data.get("verified") is not True:
                missing.append("p0-independent.json verified != true")
            p0_dwg = str(p0_data.get("drawingSHA256") or "").upper()
            if p0_dwg != expected_drawing_sha:
                missing.append("p0-independent.json drawingSHA256 与待发布图不符")
    elif review_data.get("independentP0") == "issues":
        missing.append("independentP0 状态为 issues，禁止正式发布")

    return missing


def classify_gateway_review(review_data, *, order_id, revision_round, source_sha256,
                            drawing_sha256, policy_version, trusted_record, base_dirs=()):
    """Gateway-only admission. trusted_record is an authenticated in-process lookup,
    never a file, command-line argument, model field or callback from review_data.
    A positive verdict still requires the independent publishing checks.
    """
    def reject(reason):
        return dict(releaseState="rejected", allRulesPassed=False, canPublish=False,
                    reason=reason, nonWaivableIssues=[], missingEvidence=["siteAuthorization"],
                    authorizedPending=None, pendingDeliveryNotice=None)

    if not isinstance(review_data, dict):
        return reject("invalid review")
    if (not isinstance(order_id, str) or not order_id.strip() or type(revision_round) is not int
            or revision_round < 1 or not isinstance(policy_version, str) or not policy_version.strip()):
        return reject("invalid trusted context")
    for expected, field in ((source_sha256, "sourceSHA256"), (drawing_sha256, "drawingSHA256")):
        if (not isinstance(expected, str) or len(expected) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in expected)
                or expected.upper() != str(review_data.get(field, "")).upper()):
            return reject("review identity mismatch")
    issues, pending = review_data.get("issues"), review_data.get("pendingItems")
    if not isinstance(issues, list) or not isinstance(pending, list) or any(not isinstance(i, dict) for i in pending):
        return reject("invalid review lists")
    # Reuse the native hard gates before consulting any external authorization.
    if (issues or review_data.get("verified") is not True or not pending
            or any(_is_non_waivable_pending_item(i) for i in pending)):
        return classify_review(review_data, pending_authorization={}, base_dirs=base_dirs, verify_csv_on_disk=True)
    if not callable(trusted_record):
        return reject("no authority")
    try:
        record = trusted_record(order_id, revision_round, drawing_sha256)
    except (LookupError, OSError, ValueError):
        return reject("authority unavailable")
    if (not isinstance(record, dict) or record.get("signedBy") not in ("site", "gateway")
            or record.get("orderId") != order_id or type(record.get("revisionRound")) is not int
            or record.get("revisionRound") != revision_round or record.get("policyVersion") != policy_version
            or str(record.get("sourceSha256", "")).upper() != source_sha256.upper()
            or str(record.get("drawingSha256", "")).upper() != drawing_sha256.upper()
            or not isinstance(record.get("allowedScope"), list)
            or json.dumps(record["allowedScope"], sort_keys=True, allow_nan=False)
            != json.dumps(pending, sort_keys=True, allow_nan=False)):
        return reject("order, revision, policy, final fingerprint or scope mismatch")
    proof = record.get("writtenAuthorization")
    if (not isinstance(proof, dict) or any(str(k).startswith("_") for k in proof)
            or str(proof.get("sourceSHA256", "")).upper() != source_sha256.upper()):
        return reject("missing bound written record")
    return classify_review(review_data, pending_authorization=proof, base_dirs=base_dirs, verify_csv_on_disk=True)


def classify_review(
    review_data: dict[str, Any],
    *,
    pending_authorization: dict[str, Any] | Path | str | None = None,
    base_dirs: tuple[Path, ...] = (),
    verify_csv_on_disk: bool = False,
) -> dict[str, Any]:
    """Classify a review payload into one of the three canonical release states."""
    if not isinstance(review_data, dict):
        return {
            "releaseState": "rejected",
            "allRulesPassed": False,
            "canPublish": False,
            "reason": "review.json 结构无效",
            "nonWaivableIssues": ["review-invalid"],
            "missingEvidence": [],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
        }

    verified = review_data.get("verified") is True
    issues = list(review_data.get("issues") or [])
    pending_items = list(review_data.get("pendingItems") or [])
    source_sha = str(review_data.get("sourceSHA256") or "").strip().upper() or None
    drawing_sha = str(review_data.get("drawingSHA256") or "").strip().upper() or None

    # Rule 1: Any hard issue or verified != True is strictly non-waivable -> rejected
    if not verified or issues:
        issue_codes = sorted({str(i.get("check") or "unknown-issue") for i in issues if isinstance(i, dict)})
        if not verified and not issue_codes:
            issue_codes = ["review-not-verified"]
        return {
            "releaseState": "rejected",
            "allRulesPassed": False,
            "canPublish": False,
            "reason": (
                f"存在 {len(issues)} 项阻断性复核问题（{', '.join(issue_codes[:6])}）"
                if issues
                else "终核 verified != true"
            ),
            "nonWaivableIssues": issue_codes,
            "missingEvidence": [],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
        }

    # Rule 2: Zero hard issues AND zero pending items -> all_passed
    if not pending_items:
        return {
            "releaseState": "all_passed",
            "allRulesPassed": True,
            "canPublish": True,
            "reason": "全部规则通过，无阻断项且无遗留项",
            "nonWaivableIssues": [],
            "missingEvidence": [],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
        }

    # Rule 3: Non-waivable defects cannot be smuggled inside pendingItems
    smuggled = [item for item in pending_items if _is_non_waivable_pending_item(item)]
    if smuggled:
        bad_codes = [str(item.get("code") or item.get("check") or "invalid-pending") for item in smuggled]
        return {
            "releaseState": "rejected",
            "allRulesPassed": False,
            "canPublish": False,
            "reason": f"不可豁免红线项禁止降级为待核遗留项: {', '.join(bad_codes[:6])}",
            "nonWaivableIssues": bad_codes,
            "missingEvidence": [],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
        }

    # Rule 4: Allowable pendingItems require BOTH SHA-bound written authorization AND SHA-bound pending CSV
    auth_source = pending_authorization if pending_authorization is not None else review_data.get("pendingAuthorization")
    auth_ok, auth_msg, auth_summary = _validate_authorization(
        auth_source,
        pending_items,
        expected_source_sha=source_sha,
        expected_drawing_sha=drawing_sha,
        base_dirs=base_dirs,
    )
    if not auth_ok:
        return {
            "releaseState": "rejected",
            "allRulesPassed": False,
            "canPublish": False,
            "reason": auth_msg,
            "nonWaivableIssues": [],
            "missingEvidence": ["pendingAuthorization"],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
        }

    csv_ok, csv_msg = _verify_pending_csv_binding(
        review_data,
        expected_drawing_sha=drawing_sha,
        require_on_disk=verify_csv_on_disk,
    )
    if not csv_ok:
        return {
            "releaseState": "rejected",
            "allRulesPassed": False,
            "canPublish": False,
            "reason": csv_msg,
            "nonWaivableIssues": [],
            "missingEvidence": ["pendingCSV"],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
        }

    return {
        "releaseState": "authorized_pending_delivery",
        "allRulesPassed": False,
        "canPublish": True,
        "reason": f"零阻断问题，按书面项目授权带 {len(pending_items)} 项 P06 遗留交付",
        "nonWaivableIssues": [],
        "missingEvidence": [],
        "authorizedPending": auth_summary,
        "pendingDeliveryNotice": "按项目授权带遗留交付（allRulesPassed=false，详见绑定同版 DWG SHA-256 的遗留清单 CSV）",
    }


def evaluate_publish_gate(
    review_json_path: Path | str,
    candidate_dwg_path: Path | str,
    *,
    pending_authorization: dict[str, Any] | Path | str | None = None,
    min_delivery_files: int = 1,
    require_specialized_evidence: bool = True,
    publication_directory: Path | None = None,
    gateway_context=None,
) -> dict[str, Any]:
    """Single shared publication gate used by both CLI publish_staged and MCP publish_verified_candidate."""
    review_path = Path(review_json_path)
    cand_path = Path(candidate_dwg_path)

    def reject(reason: str, *, review_data: dict[str, Any] | None = None, missing: list[str] | None = None, non_waivable: list[str] | None = None) -> dict[str, Any]:
        return {
            "releaseState": "rejected",
            "allRulesPassed": False,
            "canPublish": False,
            "reason": reason,
            "nonWaivableIssues": non_waivable or [],
            "missingEvidence": missing or [],
            "authorizedPending": None,
            "pendingDeliveryNotice": None,
            "verifiedDeliverySources": [],
            "expectedDrawingSHA256": str((review_data or {}).get("drawingSHA256") or "").upper() or None,
            "reviewData": review_data,
        }

    if not cand_path.is_file():
        return reject(f"待发布候选 DWG 不存在: {cand_path}", missing=["candidateDwg"])
    if not review_path.is_file():
        return reject(f"复核报告 review.json 不存在: {review_path}", missing=["review.json"])

    try:
        review_data = _read_json(review_path)
    except (OSError, ValueError, TypeError) as exc:
        return reject(f"无法解析 review.json: {exc}", missing=["review.json"])

    if not isinstance(review_data, dict):
        return reject("review.json 内容必须为 JSON 对象", missing=["review.json"])

    if review_data.get("releaseState") not in ("all_passed", "authorized_pending_delivery"):
        return reject("缺少准入状态或终核已拒绝，请对当前候选重新执行完整终核", review_data=review_data)

    expected_dwg_sha = str(review_data.get("drawingSHA256") or "").strip().upper()
    actual_dwg_sha = _sha256_file(cand_path)
    if not expected_dwg_sha or actual_dwg_sha != expected_dwg_sha:
        return reject(
            f"待发布图与独立重开核验指纹不一致（期望 {expected_dwg_sha or '空'}，实际 {actual_dwg_sha}）",
            review_data=review_data,
            non_waivable=["drawing-sha256-mismatch"],
        )

    if (review_data.get("verified") is not True or not isinstance(review_data.get("issues"), list)
            or not isinstance(review_data.get("pendingItems", []), list) or not isinstance(review_data.get("deliveryFiles"), list)
            or any(not isinstance(item, dict) for item in review_data.get("pendingItems", []))):
        return reject("终核状态、问题或交付清单结构无效", review_data=review_data)
    try:
        if gateway_context is not None:
            if pending_authorization is not None or not require_specialized_evidence:
                return reject("网关订单禁止自行覆盖授权或跳过专项核验", review_data=review_data)
            classification = classify_gateway_review(
                review_data, base_dirs=(review_path.parent, cand_path.parent), **gateway_context)
        else:
            classification = classify_review(
                review_data, pending_authorization=pending_authorization,
                base_dirs=(review_path.parent, cand_path.parent), verify_csv_on_disk=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        return reject(f"不能验证正式终核数据：{error}", review_data=review_data)
    if not classification["canPublish"]:
        return {
            **classification,
            "verifiedDeliverySources": [],
            "expectedDrawingSHA256": expected_dwg_sha,
            "reviewData": review_data,
        }

    if classification["releaseState"] != review_data["releaseState"]:
        return reject("书面授权与正式终核的放行状态不一致", review_data=review_data)
    approved_root = (classification.get("authorizedPending") or {}).get("publicationRoot")
    if approved_root and publication_directory is not None and not Path(publication_directory).resolve().is_relative_to(approved_root):
        return reject("发布目的地超出本张终图的书面授权范围", review_data=review_data)
    if pending_authorization is not None or gateway_context is not None:
        sealed = classify_review(review_data, base_dirs=(review_path.parent, cand_path.parent), verify_csv_on_disk=True)
        if sealed["authorizedPending"] != classification["authorizedPending"]:
            return reject("本次授权与已封存的逐项授权不一致，请重新执行终核", review_data=review_data)

    try:
        _verify_completed_review(review_path, cand_path, review_data)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        return reject(f"完整终核凭据无效：{error}", review_data=review_data, missing=[f"completed-final-review: {error}"])

    delivery_items = review_data.get("deliveryFiles") or []
    if len(delivery_items) < max(2, min_delivery_files):
        return reject(
            f"附属交付成果数量不足（至少需要 {min_delivery_files} 项，实际 {len(delivery_items)} 项）",
            review_data=review_data,
            missing=["deliveryFiles"],
        )

    verified_sources: list[dict[str, Any]] = []
    from plan_review_equivalence import OUTER_FILES
    names = {cand_path.name.casefold(), "review.json", "review-completed.json", "p0-independent.json", *OUTER_FILES}
    for df in delivery_items:
        if not isinstance(df, dict) or not df.get("path"):
            return reject("deliveryFiles 条目缺少路径", review_data=review_data, missing=["deliveryFiles"])
        src = Path(str(df["path"]))
        name = str(df.get("name") or src.name)
        exp_sha = str(df.get("sha256") or "").strip().upper()
        if Path(name).name != name or not name:
            return reject(f"交付文件名非法: {name}", review_data=review_data, non_waivable=["invalid-delivery-name"])
        if name.casefold() in names:
            return reject(f"交付文件名重复或与终核凭据冲突: {name}", review_data=review_data)
        names.add(name.casefold())
        if not src.is_file():
            return reject(f"缺少交付附属文件: {src}", review_data=review_data, missing=[name])
        actual_sha = _sha256_file(src)
        if not exp_sha or actual_sha != exp_sha:
            return reject(
                f"附属成果发生变化或指纹不符: {name}（期望 {exp_sha or '空'}，实际 {actual_sha}）",
                review_data=review_data,
                non_waivable=["delivery-sha256-mismatch"],
            )
        verified_sources.append({"path": str(src), "name": name, "sha256": exp_sha})

    extensions = {Path(item["name"]).suffix.lower() for item in verified_sources}
    if not {".pdf", ".txt"}.issubset(extensions):
        return reject("缺少同版实打 PDF 或独立核对单", missing=["deliveryFiles"])

    if require_specialized_evidence:
        missing_ev = _verify_specialized_evidence(review_data, review_path.parent, expected_dwg_sha)
        if missing_ev:
            return reject(
                "专项凭据缺失或校验未通过: " + "；".join(missing_ev),
                review_data=review_data,
                missing=missing_ev,
                non_waivable=["missing-specialized-evidence"],
            )

    return {
        **classification,
        "verifiedDeliverySources": verified_sources,
        "expectedDrawingSHA256": expected_dwg_sha,
        "reviewData": review_data,
    }


def publish_reviewed_directory(destination, candidate, audit_dir, *, pending_authorization=None, output_name=None,
                               expected_source=None, expected_basis=None, gateway_context=None):
    """Publish one sealed, fully reviewed candidate as a new immutable delivery directory."""
    dest, cand, audit = Path(destination).resolve(), Path(candidate).resolve(), Path(audit_dir).resolve()
    review_path = audit / "review.json"
    gate = evaluate_publish_gate(review_path, cand, pending_authorization=pending_authorization,
                                 publication_directory=dest, gateway_context=gateway_context)
    admission = {k: v for k, v in gate.items() if k not in ("reviewData", "verifiedDeliverySources")}
    result = dict(published=False, releaseState=gate["releaseState"], allRulesPassed=gate["allRulesPassed"],
                  reason=gate["reason"], releaseAdmission=admission)
    if not gate["canPublish"]:
        return result
    for input_path, field in ((expected_source, "sourceSHA256"), (expected_basis, "basisSHA256")):
        if input_path is not None and _sha256_file(Path(input_path)) != gate["reviewData"][field]:
            result.update(published=False, releaseState="rejected", allRulesPassed=False,
                          reason="本次请求的原图或复核依据与已封存终核不一致",
                          releaseAdmission={**admission, "canPublish":False, "releaseState":"rejected", "allRulesPassed":False})
            return result
    if (any((parent / "review-completed.json").is_file() for parent in dest.parents)
            or (any(p.name == "交付" for p in (dest, *dest.parents)) and dest.parent.name != "交付")):
        raise ValueError("正式版本必须发布成独立批次，不能在既有交付批次内部写入")
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    name = cand.name if output_name is None else output_name
    if not name or Path(name).name != name or Path(name).suffix.lower() != ".dwg":
        raise ValueError("正式 DWG 名称无效")
    entries = [(cand, name, gate["expectedDrawingSHA256"])]
    entries.extend((Path(a["path"]), a["name"], a["sha256"]) for a in gate["verifiedDeliverySources"])
    seal_file = audit / "review-completed.json"
    seal_sha = _sha256_file(seal_file)
    seal = _read_json(seal_file)
    entries += [(review_path, review_path.name, seal["reviewSHA256"]), (seal_file, seal_file.name, seal_sha),
                (audit / "p0-independent.json", "p0-independent.json", gate["reviewData"]["evidenceDigests"]["p0-independent.json"])]
    from plan_review_equivalence import OUTER_FILES, ACCOUNTING_FILE
    for rel in (*OUTER_FILES, ACCOUNTING_FILE):
        if rel in gate["reviewData"]["evidenceDigests"]:
            entries.append((audit / rel, rel, gate["reviewData"]["evidenceDigests"][rel]))
    stage = Path(tempfile.mkdtemp(prefix=".plan-publish-", dir=dest.parent))
    try:
        files = []
        for src, name, expected in entries:
            copy = stage / name
            shutil.copyfile(src, copy)
            if _sha256_file(copy) != expected:
                raise ValueError("成果暂存指纹发生变化：" + name)
            files.append(dict(path=str(dest / name), name=name, sha256=expected, size=copy.stat().st_size))
        # The new release becomes visible in one directory rename. A pre-existing release is never updated.
        if dest.exists():
            raise FileExistsError(dest)
        stage.rename(dest)
        result.update(published=True, deliveryDir=str(dest), deliveryFiles=files,
                      pendingDeliveryNotice=gate.get("pendingDeliveryNotice"))
        return result
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="command", required=True)
    check = subs.add_parser("protect-candidate")
    check.add_argument("paths", nargs="+", type=Path)
    seal = subs.add_parser("seal")
    for key in ("audit", "source", "drawing", "basis"):
        seal.add_argument(key, type=Path)
    seal.add_argument("--allow-review-repair", action="store_true")
    publish = subs.add_parser("publish")
    for key in ("audit", "drawing", "destination"):
        publish.add_argument(key, type=Path)
    publish.add_argument("--source", type=Path, required=True)
    publish.add_argument("--basis", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "protect-candidate":
        for path in args.paths:
            protect_candidate_path(path)
    elif args.command == "seal":
        seal_final_review(args.audit, args.source, args.drawing, args.basis, allow_review_repair=args.allow_review_repair)
    else:
        result = publish_reviewed_directory(args.destination, args.drawing, args.audit, expected_source=args.source,
                                            expected_basis=args.basis)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["published"] else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
