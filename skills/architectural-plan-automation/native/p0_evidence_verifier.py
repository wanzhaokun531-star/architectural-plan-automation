"""Unified documentary evidence verifier for P0-2 (recordFile, SHA-256, Markdown section, quote, and version conflicts)."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

_DOC_REF_RE = re.compile(r"(?P<file>[^#\s]+\.(?:md|txt|json|csv))(?:#(?P<section>.+))?$", re.IGNORECASE)
_INLINE_DOC_RE = re.compile(r"(?<![A-Za-z0-9_\-])([A-Za-z0-9_\-./\\]+\.(?:md|txt|json))", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_KITCHEN_LEVEL_RE = re.compile(r"厨房[^\n。；;]{0,25}?(H(?:\s*-\s*0?\.\d+)?)\b")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _norm_heading(text: str) -> str:
    s = str(text or "").strip().lstrip("#").strip()
    # Normalize GitHub-style slug dashes vs spaces and punctuation variants
    s = re.sub(r"[\s\-_—–·`*_]+", "", s)
    return s.lower()


def _norm_text(text: str) -> str:
    s = str(text or "").replace("\r\n", "\n")
    s = re.sub(r"\s+", "", s)
    return s.lower()


def extract_markdown_sections(text: str) -> list[dict[str, str]]:
    """Return all Markdown headings and their body text slices."""
    lines = text.splitlines()
    positions: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        m = _HEADING_RE.match(line.strip())
        if m:
            positions.append((idx, m.group(1).strip()))
    sections: list[dict[str, str]] = []
    for i, (start_idx, heading) in enumerate(positions):
        end_idx = positions[i + 1][0] if i + 1 < len(positions) else len(lines)
        body = "\n".join(lines[start_idx + 1 : end_idx])
        sections.append({"heading": heading, "normHeading": _norm_heading(heading), "body": body})
    return sections


def parse_reference_spec(ref_str: str | None) -> tuple[str | None, str | None]:
    raw = str(ref_str or "").strip()
    if not raw:
        return None, None
    m = _DOC_REF_RE.match(raw)
    if m:
        sec = m.group("section")
        return m.group("file").strip(), (sec.strip() if sec else None)
    if "#" in raw:
        left, right = raw.split("#", 1)
        if re.search(r"\.(?:md|txt|json|csv)$", left.strip(), re.IGNORECASE):
            return left.strip(), right.strip() or None
    return None, None


def _mentions_handle(text: str, handle: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9_])" + re.escape(handle) + r"(?![A-Za-z0-9_])", text, re.I) is not None


def _approved_opening_action(text, handle, category):
    action = {"洞口删除依据": r"删除|移除|取消|封堵|delete|remove",
              "洞口新增依据": r"新增|增设|新开|补开|add"}.get(category)
    if not action:
        return True
    for clause in re.split(r"[。；;\n]", text):
        if _mentions_handle(clause, handle) and re.search(action, clause, re.I):
            if not re.search(r"(不|禁止|暂缓|待确认|未经确认|不得|暂不)\s*(?:予以|允许)?\s*(?:" + action + ")", clause, re.I):
                return True
    return False


def _resolve_strict(file_ref: str, evidence_dir: Path | None) -> Path | None:
    p = Path(file_ref)
    if p.is_absolute():
        return p.resolve()
    if evidence_dir is None:
        return None
    # Strictly resolve relative to THIS evidence directory; never search sibling/older project folders!
    return (evidence_dir / p).resolve()


class EvidenceDocCache:
    """Cache disk reads and parsed Markdown sections during a single P0 pass."""

    def __init__(self, approved_records=()) -> None:
        self.approved_records = dict(approved_records)
        self._cache: dict[str, dict[str, Any]] = {}

    def load(self, path: Path) -> dict[str, Any] | None:
        key = str(path).lower()
        if key in self._cache:
            return self._cache[key]
        if not path.is_file():
            self._cache[key] = None
            return None
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest().upper()
        text = raw.decode("utf-8-sig", errors="replace")
        entry = {
            "path": path,
            "sha256": sha,
            "text": text,
            "normText": _norm_text(text),
            "sections": extract_markdown_sections(text),
        }
        self._cache[key] = entry
        return entry


def verify_document_reference(
    item: dict[str, Any] | str,
    *,
    evidence_dir: Path | None,
    object_label: str,
    category: str = "evidence",
    require_handle_mention: str | None = None,
    cache: EvidenceDocCache | None = None,
) -> list[dict[str, Any]]:
    """Verify a documentary evidence citation (file existence, SHA-256, Markdown section, quote).

    Preserves legitimate geometric basis ('source-dwg') untouched.
    """
    issues: list[dict[str, Any]] = []
    if cache is None:
        cache = EvidenceDocCache()

    if isinstance(item, dict) and item.get("basis") == "source-dwg" and not require_handle_mention:
        return []

    if isinstance(item, str):
        # Free-text string (e.g., openings.deleted['14B28'])
        if evidence_dir is None:
            return [dict(check="p0-evidence-file-missing", object=object_label, detail=f"{category} 缺少项目依据目录")]
        raw = item.strip()
        cited_files = _INLINE_DOC_RE.findall(raw)
        if not cited_files:
            issues.append(
                dict(
                    check="p0-evidence-unstructured",
                    object=object_label,
                    detail=f"{category} 仅以自由文本登记，缺少可校验的 recordFile/section/quote 结构化依据：{raw[:120]}",
                )
            )
            return issues
        matched_any = False
        for cf in cited_files:
            resolved = _resolve_strict(cf, evidence_dir)
            doc = cache.load(resolved) if resolved is not None else None
            if doc is None:
                issues.append(
                    dict(
                        check="p0-evidence-file-missing",
                        object=object_label,
                        detail=f"{category} 引用的依据文件 {cf} 在本轮配置目录中不存在（禁止隐式串用旧目录同名文件）",
                    )
                )
                continue
            if not resolved.is_relative_to(evidence_dir.resolve()) and cache.approved_records.get(resolved) != doc["sha256"]:
                issues.append(dict(check="p0-evidence-source-unapproved", object=object_label,
                                   detail=f"{category} 跨目录依据未经本项目来源清单绑定：{cf}"))
                continue
            if require_handle_mention and _mentions_handle(doc["text"], require_handle_mention):
                matched_any = True
                if not _approved_opening_action(doc["text"], require_handle_mention, category):
                    issues.append(dict(check="p0-evidence-action-unverified", object=object_label,
                                       detail=f"{category} 缺少对应句柄的明确操作依据"))
            elif not require_handle_mention:
                matched_any = True
        if require_handle_mention and not matched_any and not issues:
            issues.append(
                dict(
                    check="p0-evidence-handle-not-in-record",
                    object=object_label,
                    detail=(
                        f"{category} 自由文本引用了 {', '.join(cited_files)}，"
                        f"但本轮依据文件中未检出句柄 {require_handle_mention} 的确认记录"
                    ),
                )
            )
        return issues

    if not isinstance(item, dict):
        return [dict(check="p0-evidence-unstructured", object=object_label, detail=f"{category} 缺少可验证记录")]

    ref_str = item.get("reference") or item.get("evidenceRef")
    ref_file, ref_section = parse_reference_spec(ref_str)
    rec_file = item.get("recordFile") or ref_file
    rec_sha = str(item.get("recordSHA256") or "").strip().upper()
    section = str(item.get("section") or ref_section or "").strip()
    quote = str(item.get("quote") or "").strip()

    # If no documentary file reference exists at all, allow non-documentary/synthetic items when evidence_dir is absent
    if not rec_file:
        claims_confirmation = (
            item.get("basis") == "user-confirmed" or item.get("manualConfirmed") is True
            or "确认" in str(item.get("source") or "")
        )
        if rec_sha or require_handle_mention or claims_confirmation:
            issues.append(
                dict(
                    check="p0-evidence-file-missing",
                    object=object_label,
                    detail=f"{category} 缺少可追溯的本项目确认文件 recordFile",
                )
            )
        return issues

    resolved = _resolve_strict(str(rec_file), evidence_dir)
    if resolved is None:
        return [dict(check="p0-evidence-file-missing", object=object_label, detail=f"{category} 无法解析确认文件 {rec_file}")]

    doc = cache.load(resolved)
    if doc is None:
        issues.append(
            dict(
                check="p0-evidence-file-missing",
                object=object_label,
                detail=f"{category} 引用的依据文件 {rec_file} 不存在（严格限定于本轮依据目录，禁止串用他目录同名文件）",
            )
        )
        return issues

    if evidence_dir is not None and not resolved.is_relative_to(evidence_dir.resolve()):
        if cache.approved_records.get(resolved) != doc["sha256"]:
            issues.append(dict(check="p0-evidence-source-unapproved", object=object_label,
                               detail=f"{category} 跨目录依据未经本项目来源清单绑定：{rec_file}"))
    if not (section or quote or require_handle_mention or rec_sha):
        issues.append(dict(check="p0-evidence-unstructured", object=object_label,
                           detail=f"{category} 须提供可定位的章节、原文或冻结文件指纹：{rec_file}"))
    if rec_sha and doc["sha256"] != rec_sha:
        issues.append(
            dict(
                check="p0-evidence-sha-mismatch",
                object=object_label,
                detail=f"{category} 引用的 {rec_file} 指纹不符（期望 {rec_sha[:12]}…，实际 {doc['sha256'][:12]}…）",
            )
        )

    matched_section_body: str | None = None
    if section:
        norm_target = _norm_heading(section)
        matched = next(
            (
                s for s in doc["sections"]
                if s["normHeading"] == norm_target
            ),
            None,
        )
        if matched is None:
            avail = " / ".join(s["heading"] for s in doc["sections"][:5]) or "无标题"
            issues.append(
                dict(
                    check="p0-evidence-section-missing",
                    object=object_label,
                    detail=(
                        f"{category} 引用的章节「{rec_file}#{section}」在本轮文件中不存在"
                        f"（当前文件仅含标题：{avail}）"
                    ),
                )
            )
        else:
            matched_section_body = matched["body"]

    if require_handle_mention and (not section or matched_section_body is not None):
        scope = quote or (matched_section_body if matched_section_body is not None else doc["text"])
        if not _mentions_handle(scope, require_handle_mention):
            issues.append(dict(check="p0-evidence-handle-not-in-record", object=object_label,
                               detail=f"{category} 引用范围中未检出完整句柄 {require_handle_mention}"))
        elif not _approved_opening_action(scope, require_handle_mention, category):
            issues.append(dict(check="p0-evidence-action-unverified", object=object_label,
                               detail=f"{category} 引用范围未明确批准对该句柄的操作"))
    if quote:
        norm_q = _norm_text(quote)
        search_space = _norm_text(matched_section_body) if matched_section_body is not None else doc["normText"]
        if norm_q and norm_q not in search_space:
            issues.append(
                dict(
                    check="p0-evidence-quote-mismatch",
                    object=object_label,
                    detail=f"{category} 引用的原文 quote 未在 {rec_file}{'#' + section if section else ''} 中匹配到",
                )
            )

    return issues


def check_confirmation_version_conflicts(
    evidence: dict[str, Any],
    *,
    evidence_dir: Path | None,
    cache: EvidenceDocCache | None = None,
) -> list[dict[str, Any]]:
    """Detect conflicting project facts (e.g. kitchen structural level H vs H-0.050) across confirmation files."""
    if cache is None:
        cache = EvidenceDocCache()
    issues: list[dict[str, Any]] = []

    raw_files: list[dict[str, Any]] = []
    for key in ("confirmationRecords", "confirmationFiles"):
        val = evidence.get(key)
        if isinstance(val, list):
            for entry in val:
                if isinstance(entry, str):
                    raw_files.append({"recordFile": entry})
                elif isinstance(entry, dict) and entry.get("recordFile"):
                    raw_files.append(entry)

    comp = evidence.get("confirmedComponents") or {}
    if isinstance(comp, dict) and isinstance(comp.get("confirmationSources"), list):
        for entry in comp["confirmationSources"]:
            if isinstance(entry, dict) and entry.get("recordFile"):
                raw_files.append(entry)

    resolution = evidence.get("confirmationVersionResolution")
    if not isinstance(resolution, dict):
        resolution = comp.get("conflictResolution") if isinstance(comp, dict) else None
    has_resolution = bool(
        isinstance(resolution, dict)
        and str(resolution.get("authoritativeFile") or "").strip()
        and str(resolution.get("resolutionBasis") or resolution.get("basis") or "").strip()
    )

    if len(raw_files) < 2 or has_resolution:
        return issues

    seen: set[str] = set()
    kitchen_levels: list[tuple[str, set[str]]] = []
    for entry in raw_files:
        rf = str(entry["recordFile"])
        resolved = _resolve_strict(rf, evidence_dir)
        if resolved is None:
            continue
        k = str(resolved).lower()
        if k in seen:
            continue
        seen.add(k)
        doc = cache.load(resolved)
        if doc is None:
            continue
        found = {re.sub(r"\s+", "", m.group(1).upper()) for m in _KITCHEN_LEVEL_RE.finditer(doc["text"])}
        if found:
            kitchen_levels.append((str(entry.get("label") or resolved.name), found))

    if len(kitchen_levels) >= 2:
        first_label, first_vals = kitchen_levels[0]
        for other_label, other_vals in kitchen_levels[1:]:
            if first_vals != other_vals:
                issues.append(
                    dict(
                        check="p0-evidence-version-conflict",
                        object="厨房结构标高",
                        detail=(
                            f"同名/多轮确认记录存在未消歧口径冲突：{first_label} 写明厨房结构标高 {', '.join(sorted(first_vals))}，"
                            f"而 {other_label} 写明 {', '.join(sorted(other_vals))}"
                        ),
                    )
                )
                break
    return issues


def approved_document_cache(evidence, evidence_dir):
    approved = {}
    for key in ("confirmationRecords", "confirmationFiles"):
        for record in evidence.get(key) or ():
            if isinstance(record, dict):
                file = record.get("recordFile") or record.get("path")
                sha = str(record.get("recordSHA256") or record.get("sha256") or "").upper()
                if file and re.fullmatch("[A-F0-9]{64}", sha):
                    approved[(Path(evidence_dir) / file).resolve()] = sha
    return EvidenceDocCache(approved.items())


def confirmed_window_sides(evidence):
    """Only a pinned, affirmative statement about this window may resolve a room's ambiguous shell."""
    from p0_openings import _handle_records, _positive_source
    directory = evidence.get('_evidenceDirectory')
    if not directory:
        return {}
    directory = Path(directory)
    cache = approved_document_cache(evidence, directory)
    sides = {}
    terms = {'exterior': r'外窗|临室外|朝向室外|\bexterior\b', 'interior': r'内窗|\binterior\b'}
    for handle, item in _handle_records(evidence.get('openings')).get('locations', {}).items():
        if not isinstance(item, dict) or item.get('side') not in terms or item.get('basis') != 'user-confirmed':
            continue
        quote = str(item.get('quote') or '')
        if not (item.get('recordFile') and item.get('recordSHA256') and _positive_source(item.get('source'))
                and _positive_source(quote) and not verify_document_reference(item, evidence_dir=directory,
                    object_label=handle, category='卫生间窗段内外依据', require_handle_mention=handle, cache=cache)):
            continue
        statements = [s for s in re.split(r'[，,。；;\n]', quote) if _mentions_handle(s, handle)]
        side = item['side']
        opposite = terms['interior' if side == 'exterior' else 'exterior']
        if (any(re.search(terms[side], s, re.I) for s in statements)
                and not any(re.search(opposite, s, re.I) or re.search(
                    r'否认|拒绝|并非|不是|不属|不临|非外窗|非内窗|取消|作废|[?？]|\bnot\b', s, re.I)
                    for s in statements)):
            sides[handle] = side
    return sides


def verify_bathroom_exhaust_record(item, evidence, directory):
    """Bind an adopted special PD1 position to the named room, wall and project document."""
    from p0_openings import _positive_source
    if item.get('basis') != 'user-confirmed':
        return
    door = str(item.get('doorHandle') or '').strip().upper()
    wall = str(item.get('wall') or '').strip().upper()
    window = str(item.get('windowHandle') or '').strip().upper()
    quote = str(item.get('quote') or '')
    mode = item.get('mode')
    positions = {'window-center': r'(?:窗(?:洞)?(?:的)?(?:中心|中点)|窗中|window.center)',
                 'partial-window': r'窗段|局部窗|partial.window',
                 'exterior-wall': r'实墙|实壁|外墙.{0,10}孔|exterior.wall'}
    facts = [s for s in re.split(r'[。；;\n]', quote) if _mentions_handle(s, door) and _mentions_handle(s, 'PD1')]
    if not (door and wall and item.get('recordFile') and item.get('recordSHA256') and _positive_source(quote)
            and _positive_source(item.get('reference')) and mode in positions
            and any(_mentions_handle(s, wall) and re.search(positions[mode], s, re.I)
                    and (mode == 'exterior-wall' or window and _mentions_handle(s, window)) for s in facts)
            and not re.search(r'取消|作废|不采用|不得|拒绝|不在|不可|建议|备选|[?？]', quote)):
        raise ValueError('特殊 PD1 排风须提供同室门柄、宿主墙、孔号和采用位置的确定原文与文件指纹')
    problems = verify_document_reference(item, evidence_dir=directory, object_label=door,
        category='卫生间排风选择', require_handle_mention=door, cache=approved_document_cache(evidence, directory))
    if problems:
        raise ValueError('；'.join(p['detail'] for p in problems))


def ordinary_exterior_numbers(evidence):
    """Only a per-door, documented ordinary-door number can supplement exterior door type rules."""
    from p0_openings import _handle_records, _positive_source
    directory = evidence.get('_evidenceDirectory')
    if not directory:
        return {}
    directory = Path(directory)
    cache = approved_document_cache(evidence, directory)
    accepted = {}
    for handle, item in _handle_records(evidence.get('openings')).get('doors', {}).items():
        if not isinstance(item, dict) or item.get('type') != 'ordinary' or item.get('basis') != 'user-confirmed':
            continue
        number = str(item.get('adoptedNumber') or '')
        quote = str(item.get('quote') or '')
        if not (re.fullmatch(r'M\d{4,}[A-Z]?', number) and item.get('recordFile') and item.get('recordSHA256')
                and _positive_source(quote) and _positive_source(item.get('source'))):
            continue
        issues = verify_document_reference(item, evidence_dir=directory, object_label=handle,
            category='普通外门自身编号', require_handle_mention=handle, cache=cache)
        if issues:
            continue
        clauses = [s for s in re.split(r'[。；;\n]', quote) if _mentions_handle(s, handle)]
        # The door type and adopted number have to belong to the same local decision.
        if (any(re.search(r'普通(?:单扇|双扇)?(?:平开)?门|一般平开门|\bordinary\b', s, re.I)
                and _mentions_handle(s, number) for s in clauses)
                and not any(re.search(r'取消|作废|拒绝|并非|不是|不采用|不同意|不批准|不得|备选|建议|是否|[?？]|推拉门|防盗门', s)
                            or set(re.findall(r'(?<![A-Z0-9])(?:M|FMD|LM)\d{4,}[A-Z]?(?![A-Z0-9])', s, re.I)) - {number}
                            for s in clauses)):
            accepted[handle] = number
    return accepted


def audit_evidence_references(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """Run unified P0-2 documentary citation checks across openings, axes, holes, and datums."""
    evidence_dir_raw = evidence.get("_evidenceDirectory")
    evidence_dir = Path(evidence_dir_raw) if evidence_dir_raw else None
    if evidence_dir is None:
        return []

    cache = approved_document_cache(evidence, evidence_dir)
    issues: list[dict[str, Any]] = []

    # 1. Openings: doors, locations, dimensions, crossStorey, deleted, added, storeyRegistration
    openings = evidence.get("openings") or {}
    if isinstance(openings, dict):
        for section_key, label in (("doors", "门用途依据"), ("locations", "洞口内外定位依据"), ("dimensions", "洞口尺寸依据")):
            mapping = openings.get(section_key)
            if isinstance(mapping, dict):
                for h, entry in sorted(mapping.items()):
                    issues.extend(
                        verify_document_reference(
                            entry,
                            evidence_dir=evidence_dir,
                            object_label=str(h).upper(),
                            category=label,
                            require_handle_mention=(str(h).upper() if isinstance(entry, dict)
                                and entry.get("basis") != "source-dwg" and
                                (entry.get("recordFile") or entry.get("reference") or entry.get("evidenceRef")
                                 or entry.get("basis") == "user-confirmed" or "确认" in str(entry.get("source", ""))) else None),
                            cache=cache,
                        )
                    )
        for group in openings.get("crossStorey") or ():
            if isinstance(group, dict):
                grp_obj = ",".join(str(h).upper() for h in (group.get("handles") or ())) or str(group.get("code") or "crossStorey")
                issues.extend(
                    verify_document_reference(
                        group,
                        evidence_dir=evidence_dir,
                        object_label=grp_obj,
                        category="跨层通窗依据",
                        cache=cache,
                    )
                )
        deleted = openings.get("deleted")
        if isinstance(deleted, dict):
            for h, entry in sorted(deleted.items()):
                nh = str(h).upper()
                issues.extend(
                    verify_document_reference(
                        entry,
                        evidence_dir=evidence_dir,
                        object_label=nh,
                        category="洞口删除依据",
                        require_handle_mention=nh,
                        cache=cache,
                    )
                )
        added = openings.get("added")
        if isinstance(added, dict):
            for h, entry in sorted(added.items()):
                nh = str(h).upper()
                issues.extend(
                    verify_document_reference(
                        entry,
                        evidence_dir=evidence_dir,
                        object_label=nh,
                        category="洞口新增依据",
                        require_handle_mention=nh,
                        cache=cache,
                    )
                )

    # 2. Axes: offsetAxisStoreys & offsetWallAxes
    for floor_key, reg in sorted((evidence.get("offsetAxisStoreys") or {}).items()):
        if isinstance(reg, dict):
            issues.extend(
                verify_document_reference(
                    reg,
                    evidence_dir=evidence_dir,
                    object_label=f"storeyRegistration:{floor_key}",
                    category="楼层配准依据",
                    cache=cache,
                )
            )
    for item in evidence.get("offsetWallAxes") or ():
        if isinstance(item, dict):
            issues.extend(
                verify_document_reference(
                    item,
                    evidence_dir=evidence_dir,
                    object_label=str(item.get("wallHandle") or "offsetWallAxis").upper(),
                    category="偏墙定位轴依据",
                    cache=cache,
                )
            )

    # 3. Holes: holeRegions, noKitchens, noWetAreas
    for region in evidence.get("holeRegions") or ():
        if isinstance(region, dict):
            issues.extend(
                verify_document_reference(
                    region,
                    evidence_dir=evidence_dir,
                    object_label=str(region.get("id") or "holeRegion"),
                    category="厨卫留洞区域依据",
                    cache=cache,
                )
            )
    for key, label in (("noKitchens", "无厨房楼层依据"), ("noWetAreas", "无湿区楼层依据")):
        item = evidence.get(key)
        if isinstance(item, dict):
            issues.extend(
                verify_document_reference(
                    item,
                    evidence_dir=evidence_dir,
                    object_label=key,
                    category=label,
                    cache=cache,
                )
            )

    # 4. Datums: check Markdown #section anchor for user-confirmed datums & retiredDatums (preserve source-dwg & skp-measured!)
    for datum in (*(evidence.get("datums") or ()), *(evidence.get("nonFinishDatums") or ())):
        if isinstance(datum, dict) and str(datum.get("basis") or "").strip().lower() == "user-confirmed":
            issues.extend(
                verify_document_reference(
                    datum,
                    evidence_dir=evidence_dir,
                    object_label=str(datum.get("location") or "datum"),
                    category="完成面标高依据",
                    cache=cache,
                )
            )
    for datum in evidence.get("retiredDatums") or ():
        if isinstance(datum, dict) and str(datum.get("basis") or "").strip().lower() == "user-confirmed":
            ret_h = str(datum.get("handle") or "").strip().upper() or None
            issues.extend(
                verify_document_reference(
                    datum,
                    evidence_dir=evidence_dir,
                    object_label=str(ret_h or datum.get("location") or "retiredDatum"),
                    category="标高退役依据",
                    require_handle_mention=ret_h,
                    cache=cache,
                )
            )

    # 5. Cross-version confirmation conflicts (e.g., round-1 H-0.050 vs round-2 H)
    issues.extend(check_confirmation_version_conflicts(evidence, evidence_dir=evidence_dir, cache=cache))
    return issues
