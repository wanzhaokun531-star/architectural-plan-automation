"""Intake manifest reconciliation, frozen read-only snapshot binding, atomic dir locking, and receipt verification."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
from typing import Any, Iterator

from plan_intake_checklist import (
    CHECKLIST_CATEGORY_DEFS,
    CHECKLIST_CONTRACT,
    WEBSITE_CHANNEL_LIMIT_CHARS,
    WEBSITE_SUMMARY_CONTRACT,
    _audit_per_floor_elevations,
    build_unified_confirmation_checklist,
    build_website_confirmation_summary,
    render_unified_confirmation_markdown,
)
from plan_runtime_identity import digest, read, write_new

INPUTS_MANIFEST_CONTRACT = 'plan.intake-inputs-manifest.v1'
INTAKE_RECEIPT_CONTRACT = 'plan.intake-run-receipt.v1'

VALID_ROLES = ('primary_dwg', 'companion', 'annotation', 'baseline')
VALID_EXTRA_ROLES = ('companion', 'annotation', 'baseline')
VALID_REVIEW_STATUSES = ('reviewed_full', 'reviewed_partial', 'unreviewed', 'unreadable')

_SHA256_RE = re.compile(r'^[0-9A-Fa-f]{64}$')
_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_MANIFEST_KEYS = frozenset({
    'contract', 'schemaVersion', 'jobManifest', 'extraInputs', 'reviewRecords',
    'unreadScope', 'expectedInputDigests', 'runId', 'reservationToken',
})
_EXTRA_KEYS = frozenset({
    'path', 'inputId', 'role', 'materialRound', 'reviewStatus',
    'reviewedScope', 'unreviewedScope', 'reviewEvidence', 'snapshotSHA256', 'reason',
})
_REVIEW_KEYS = frozenset({
    'inputId', 'path', 'reviewStatus', 'reviewedScope', 'unreviewedScope', 'reviewEvidence', 'snapshotSHA256', 'reason',
})
PRIOR_INTAKE_MARKERS = (
    'intake-run-receipt.json', 'intake-summary.json', 'intake-confirmation.md',
    'plan-draft.json', 'review-basis-draft.json', 'p0-evidence-draft.json',
)
RECEIPT_PRODUCTS = (
    'intake-summary.json', 'intake-confirmation.md', 'plan-draft.json',
    'review-basis-draft.json', 'p0-evidence-draft.json', 'timing-breakdown.json',
)


def _norm_path_key(raw: str | Path) -> str:
    return os.path.normcase(str(Path(raw).resolve()))


def _norm_sha(value: Any, *, field: str, required: bool = False) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f'{field} 为必填 64 位十六进制 SHA-256')
        return None
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value.strip()):
        raise ValueError(f'{field} 须为 64 位十六进制 SHA-256：{value!r}')
    return value.strip().upper()


def _opt_str(value: Any, *, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f'{field} 须为字符串或 null')
    return value.strip() or None


def _as_list(val: Any, name: str) -> list[Any]:
    if val is None:
        return []
    if not isinstance(val, list):
        raise ValueError(f'{name} 须为数组')
    return val


def _validate_review_fields(item: dict[str, Any], label: str, *, default_status: str | None) -> dict[str, Any]:
    status = default_status if (default_status is not None and item.get('reviewStatus') is None) else item.get('reviewStatus')
    if not isinstance(status, str) or status not in VALID_REVIEW_STATUSES:
        raise ValueError(f'{label}.reviewStatus 非法：{status!r}')
    need_bind = status in ('reviewed_full', 'reviewed_partial')
    evidence = _opt_str(item.get('reviewEvidence'), field=f'{label}.reviewEvidence')
    snap_sha = _norm_sha(item.get('snapshotSHA256'), field=f'{label}.snapshotSHA256', required=need_bind)
    if need_bind and not evidence:
        raise ValueError(f'{label} 标记为 {status} 时 reviewEvidence 为必填')
    return dict(
        reviewStatus=status, reviewEvidence=evidence, snapshotSHA256=snap_sha,
        reviewedScope=_opt_str(item.get('reviewedScope'), field=f'{label}.reviewedScope'),
        unreviewedScope=_opt_str(item.get('unreviewedScope'), field=f'{label}.unreviewedScope'),
        reason=_opt_str(item.get('reason'), field=f'{label}.reason'),
    )


def _norm_extra_item(item: Any, idx: int) -> dict[str, Any]:
    # Keep role=None when omitted/string so manifest role (baseline/annotation) is preserved (F17)
    if isinstance(item, str):
        cleaned = item.strip()
        if not cleaned:
            raise ValueError(f'extraInputs[{idx}] 路径不能为空')
        return dict(path=cleaned, inputId=None, role=None, materialRound=None, reviewStatus='unreviewed',
                    reviewedScope=None, unreviewedScope=None, reviewEvidence=None, snapshotSHA256=None, reason=None, _fromString=True)
    if not isinstance(item, dict):
        raise ValueError(f'extraInputs[{idx}] 须为字符串或对象')
    unknown = sorted(set(item) - _EXTRA_KEYS)
    if unknown:
        raise ValueError(f'extraInputs[{idx}] 包含未允许字段：{", ".join(unknown)}')
    raw_path = item.get('path')
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError(f'extraInputs[{idx}].path 为必填非空字符串')
    role = item.get('role')
    if role is not None and (not isinstance(role, str) or role not in VALID_EXTRA_ROLES):
        raise ValueError(f'extraInputs[{idx}].role 非法：{role!r}')
    mround = item.get('materialRound')
    if mround is not None and (isinstance(mround, bool) or not isinstance(mround, int)):
        raise ValueError(f'extraInputs[{idx}].materialRound 须为整数或 null')
    rev = _validate_review_fields(item, f'extraInputs[{idx}]', default_status='unreviewed')
    return dict(path=raw_path.strip(), inputId=_opt_str(item.get('inputId'), field=f'extraInputs[{idx}].inputId'),
                role=role, materialRound=mround, _fromString=False, **rev)


def _norm_review_record(item: Any, idx: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f'reviewRecords[{idx}] 须为对象')
    unknown = sorted(set(item) - _REVIEW_KEYS)
    if unknown:
        raise ValueError(f'reviewRecords[{idx}] 包含未允许字段：{", ".join(unknown)}')
    iid = _opt_str(item.get('inputId'), field=f'reviewRecords[{idx}].inputId')
    pval = _opt_str(item.get('path'), field=f'reviewRecords[{idx}].path')
    if not iid and not pval:
        raise ValueError(f'reviewRecords[{idx}] 须至少提供 inputId 或 path')
    return dict(inputId=iid, path=pval, **_validate_review_fields(item, f'reviewRecords[{idx}]', default_status=None))


def _merge_extra(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    if existing.get('_fromString') and not incoming.get('_fromString'):
        return dict(incoming)
    if incoming.get('_fromString') and not existing.get('_fromString'):
        return dict(existing)
    if _norm_path_key(existing['path']) != _norm_path_key(incoming['path']):
        raise ValueError(f"extraInputs 定义冲突：同一 inputId={existing.get('inputId')} 指向不同路径")
    merged = dict(existing)
    for k in ('inputId', 'role', 'materialRound', 'reviewStatus', 'reviewedScope', 'unreviewedScope',
              'reviewEvidence', 'snapshotSHA256', 'reason'):
        a, b = existing.get(k), incoming.get(k)
        if a is None and b is not None:
            merged[k] = b
        elif a is not None and b is not None and a != b:
            raise ValueError(f'extraInputs 字段 {k} 冲突：{a!r} vs {b!r}')
    merged['_fromString'] = bool(existing.get('_fromString') and incoming.get('_fromString'))
    return merged


def normalize_inputs_manifest(
    *, inputs_manifest: Path | str | dict[str, Any] | None = None, job_manifest: Path | str | None = None,
    extra_inputs: list[Any] | None = None, review_records: list[Any] | None = None,
    unread_scope: list[str] | None = None, expected_input_digests: dict[str, Any] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Normalize and validate `plan.intake-inputs-manifest.v1` with explicit CLI/manifest coexistence rules."""
    if isinstance(inputs_manifest, (str, Path)):
        base = read(Path(inputs_manifest))
        if not isinstance(base, dict):
            raise ValueError('inputs-manifest 须为 JSON 对象')
    elif isinstance(inputs_manifest, dict):
        base = dict(inputs_manifest)
    elif inputs_manifest is None:
        base = {}
    else:
        raise ValueError('inputs_manifest 须为路径或 dict')

    unknown = sorted(set(base) - _MANIFEST_KEYS)
    if unknown:
        raise ValueError(f'inputs-manifest 包含未允许字段：{", ".join(unknown)}')
    if 'contract' in base and base['contract'] != INPUTS_MANIFEST_CONTRACT:
        raise ValueError(f"不支持的 inputs-manifest contract：{base['contract']!r}")
    if isinstance(base.get('schemaVersion', 1), bool) or base.get('schemaVersion', 1) != 1:
        raise ValueError(f"不支持的 inputs-manifest schemaVersion：{base.get('schemaVersion')!r}")

    m_job = _opt_str(base.get('jobManifest'), field='jobManifest')
    c_job = _opt_str(str(job_manifest) if job_manifest is not None else None, field='job_manifest')
    if m_job and c_job and _norm_path_key(m_job) != _norm_path_key(c_job):
        raise ValueError(f'jobManifest 冲突：--job-manifest ({c_job}) 与 inputs-manifest ({m_job}) 不一致')

    merged_extras, by_id, by_path = [], {}, {}
    for idx, raw_item in enumerate([*_as_list(base.get('extraInputs'), 'extraInputs'), *_as_list(extra_inputs, 'extra_inputs')]):
        norm = _norm_extra_item(raw_item, idx)
        iid, pkey = norm.get('inputId'), _norm_path_key(norm['path'])
        pos = by_id.get(iid) if iid else None
        if pos is None and pkey in by_path:
            pos = by_path[pkey]
            ex_id = merged_extras[pos].get('inputId')
            if iid and ex_id and iid != ex_id:
                raise ValueError(f'extraInputs 冲突：同一路径 {norm["path"]} 被赋予不同 inputId ({ex_id} vs {iid})')
        if pos is not None:
            merged_extras[pos] = _merge_extra(merged_extras[pos], norm)
            by_path[_norm_path_key(merged_extras[pos]['path'])] = pos
            if merged_extras[pos].get('inputId'):
                by_id[merged_extras[pos]['inputId']] = pos
        else:
            pos = len(merged_extras)
            merged_extras.append(norm)
            by_path[pkey] = pos
            if iid:
                by_id[iid] = pos

    norm_reviews = [_norm_review_record(it, i) for i, it in enumerate([*_as_list(base.get('reviewRecords'), 'reviewRecords'), *_as_list(review_records, 'review_records')])]
    merged_unread: list[str] = []
    for raw_u in [*_as_list(base.get('unreadScope'), 'unreadScope'), *_as_list(unread_scope, 'unread_scope')]:
        if not isinstance(raw_u, str):
            raise ValueError('unreadScope 元素须为字符串')
        if raw_u.strip() and raw_u.strip() not in merged_unread:
            merged_unread.append(raw_u.strip())

    exp_dig = expected_input_digests if expected_input_digests is not None else base.get('expectedInputDigests')
    if exp_dig is not None and not isinstance(exp_dig, dict):
        raise ValueError('expectedInputDigests 须为对象或 null')
    eff_run_id = _opt_str(run_id, field='run_id') or _opt_str(base.get('runId'), field='runId')
    res_tok = _opt_str(base.get('reservationToken'), field='reservationToken')
    return dict(
        contract=INPUTS_MANIFEST_CONTRACT, schemaVersion=1, jobManifest=c_job or m_job,
        extraInputs=[{k: v for k, v in r.items() if not k.startswith('_')} for r in merged_extras],
        reviewRecords=norm_reviews, unreadScope=merged_unread, expectedInputDigests=exp_dig,
        runId=eff_run_id, reservationToken=res_tok,
    )


def ensure_clean_intake_output_dir(output_dir: Path) -> None:
    """Refuse overwriting an output directory that already holds prior intake artifacts."""
    if not output_dir.exists():
        return
    for name in PRIOR_INTAKE_MARKERS:
        if (output_dir / name).exists():
            raise FileExistsError(f'目标体检目录已包含旧产物 {name}，请使用全新隔离目录：{output_dir}')
    if (output_dir / 'input-snapshots').exists() or any(p.is_dir() for p in output_dir.glob('survey-*')):
        raise FileExistsError(f'目标体检目录已包含旧快照或 survey-* 子目录，请使用全新隔离目录：{output_dir}')


@contextmanager
def acquire_intake_output_dir(output_dir: Path, *, run_id: str, reservation_token: str | None = None) -> Iterator[Path]:
    """Atomically claim an intake output directory and enforce MCP reservation ownership handoff (F19)."""
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    lock_path = out / '.intake-in-progress.lock'
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise FileExistsError(f'目标体检目录正被另一体检进程独占：{out}') from exc
    reserved_path = out / '.intake-mcp-reserved.json'
    handoff_claimed = False
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump({'pid': os.getpid(), 'runId': run_id}, fh)
        if reserved_path.is_file():
            try:
                meta = read(reserved_path)
            except (OSError, ValueError) as exc:
                raise FileExistsError(f'目标目录存在损坏的 MCP 预留标记，禁止占用：{out}') from exc
            if (not isinstance(meta, dict) or not reservation_token
                    or str(meta.get('reservationToken') or '') != str(reservation_token)
                    or str(meta.get('runId') or '') != str(run_id)):
                raise FileExistsError(f"目标体检目录已被 MCP 作业预留（runId={meta.get('runId') if isinstance(meta, dict) else '?'}），非匹配子进程或普通 CLI 禁止占用：{out}")
            handoff_claimed = True
        elif reservation_token:
            raise FileExistsError(f'携带 MCP 预留凭据但目标目录缺少对应预留标记：{out}')
        ensure_clean_intake_output_dir(out)
        yield out
    finally:
        if handoff_claimed:
            reserved_path.unlink(missing_ok=True)
        lock_path.unlink(missing_ok=True)


class _SourceUnreadableError(OSError):
    """Raised ONLY when opening or reading the source input file fails (distinct from snapshot write errors, F9)."""


def _safe_snap_name(index: int, name: str) -> str:
    cleaned = _UNSAFE_FILENAME_RE.sub('_', Path(name).name).strip(' .') or 'file'
    return f'{index:02d}-{cleaned[:120]}'


def _copy_readonly_snapshot(src: Path, dst: Path) -> tuple[str, int]:
    """Copy a file into the isolated snapshot directory, separating source-read OSError from dest-write OSError (F9)."""
    try:
        pre_sha = digest(src)
        size_bytes = src.stat().st_size
    except OSError as exc:
        raise _SourceUnreadableError(f'源文件不可读：{src.name} ({exc})') from exc
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Read from src under _SourceUnreadableError; let dst open/write/flush OSError propagate raw!
    try:
        src_fh = src.open('rb')
    except OSError as exc:
        raise _SourceUnreadableError(f'源文件无法打开：{src.name} ({exc})') from exc
    try:
        with src_fh, dst.open('wb') as dst_fh:
            while True:
                try:
                    chunk = src_fh.read(1024 * 1024)
                except OSError as exc:
                    raise _SourceUnreadableError(f'源文件读取失败：{src.name} ({exc})') from exc
                if not chunk:
                    break
                dst_fh.write(chunk)
    except Exception:
        dst.unlink(missing_ok=True)
        raise
    snap_sha = digest(dst)
    try:
        post_sha = digest(src)
    except OSError as exc:
        dst.unlink(missing_ok=True)
        raise _SourceUnreadableError(f'源文件复制后重读失败：{src.name} ({exc})') from exc
    if pre_sha != snap_sha or post_sha != snap_sha:
        dst.unlink(missing_ok=True)
        raise ValueError(f'快照复制期间字节变化（TOCTOU），中止生成确认结论：{src.name}')
    try:
        os.chmod(dst, stat.S_IREAD)
    except OSError:
        pass
    return snap_sha, size_bytes


def freeze_primary_source_snapshot(
    source: Path,
    output_dir: Path,
    *,
    expected_source_tag: Any = None,
) -> tuple[Path, str, int]:
    """Freeze a read-only copy of the primary DWG under `<run_dir>/input-snapshots/` BEFORE CAD survey (F2, F6)."""
    if isinstance(expected_source_tag, dict):
        if expected_source_tag.get('missing') is True:
            raise ValueError('主图在请求摘要阶段不存在，拒绝绑定到新出现的主图（TOCTOU）')
        if expected_source_tag.get('unreadable') is True:
            raise ValueError('主图在请求摘要阶段不可读，拒绝继续体检（TOCTOU）')
        exp_sha = str(expected_source_tag.get('sha256') or '').strip().upper() or None
    elif isinstance(expected_source_tag, str) and expected_source_tag.strip():
        exp_sha = expected_source_tag.strip().upper()
    else:
        exp_sha = None
    snap_path = output_dir / 'input-snapshots' / _safe_snap_name(0, source.name)
    snap_sha, size_bytes = _copy_readonly_snapshot(source, snap_path)
    if exp_sha and snap_sha != exp_sha:
        raise ValueError(f'主图在请求摘要与快照冻结之间发生变更（TOCTOU，期望={exp_sha}，实际={snap_sha}）')
    return snap_path, snap_sha, size_bytes


def verify_survey_receipt(source_for_cad: Path, step_out: Path, *, expected_source_sha: str | None = None) -> tuple[str, dict[str, Any], Path]:
    """Strictly verify CAD survey receipt.json, source SHA-256, survey.json, and all list-*.txt products."""
    receipt_path = step_out / 'receipt.json'
    if not receipt_path.is_file():
        raise ValueError(f'缺少原图体检回执 receipt.json：{receipt_path}')
    receipt = read(receipt_path)
    if not isinstance(receipt, dict) or receipt.get('mode') != 'survey':
        raise ValueError(f'原图体检回执模式无效：{receipt_path}')
    actual_sha = digest(source_for_cad)
    rec_sha = str(receipt.get('sourceSHA256') or '').strip().upper()
    if not rec_sha or rec_sha != actual_sha:
        raise ValueError(f'原图体检回执 sourceSHA256 不匹配（回执={rec_sha}，当前={actual_sha}）')
    if expected_source_sha and str(expected_source_sha).strip().upper() != actual_sha:
        raise ValueError(f'主图在快照冻结与 CAD 实读之间发生变化（期望={expected_source_sha}，实际={actual_sha}）')
    products = receipt.get('products')
    if not isinstance(products, dict):
        raise ValueError('原图体检回执缺少 products 摘要表')
    survey_path = step_out / 'survey.json'
    if not survey_path.is_file() or str(products.get('survey.json') or '').strip().upper() != digest(survey_path):
        raise ValueError('survey.json 缺失或摘要与 receipt.json 不一致')
    disk_lists = sorted(p.name for p in step_out.glob('list-*.txt') if p.is_file())
    rec_lists = sorted(k for k in products if k.startswith('list-') and k.endswith('.txt'))
    if disk_lists != rec_lists:
        raise ValueError(f'list-*.txt 产物集合与 receipt.json 不一致（磁盘={len(disk_lists)}，回执={len(rec_lists)}）')
    for name in disk_lists:
        if str(products.get(name) or '').strip().upper() != digest(step_out / name):
            raise ValueError(f'{name} 摘要与 receipt.json 不一致')
    return actual_sha, receipt, receipt_path


def _parse_job_manifest_entries(job_data: dict[str, Any], job_root: Path) -> list[dict[str, Any]]:
    """Extract workspace-bounded entries from job.json using job-relative inputIds (F4, F16)."""
    root_resolved = job_root.resolve()
    entries: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    def alloc_id(rel_posix: str, mround: int | None, idx: int, sha: str | None) -> str:
        cand = rel_posix.strip().lstrip('/')
        if not cand:
            cand = f"round{mround if isinstance(mround, int) else 0}:{idx:02d}:file"
        if cand in used_ids:
            cand = f"{cand}:{(sha or '')[:8].lower() or f'{idx:02d}'}"
        while cand in used_ids:
            cand = f'{cand}_{len(used_ids)}'
        used_ids.add(cand)
        return cand

    def resolve_bounded(raw_path: str, section: str, idx: int) -> tuple[Path, str]:
        cand = Path(raw_path)
        resolved = cand.resolve() if cand.is_absolute() else (root_resolved / cand).resolve()
        if not resolved.is_relative_to(root_resolved):
            raise ValueError(f'job.json {section}[{idx}] 路径越界（位于作业根目录之外）：{raw_path}')
        rel_posix = resolved.relative_to(root_resolved).as_posix()
        return resolved, rel_posix

    raw_files = job_data.get('files')
    if not isinstance(raw_files, list) or not raw_files:
        raise ValueError('job.json 缺少非空 files 列表')
    for idx, row in enumerate(raw_files, 1):
        if not isinstance(row, dict):
            raise ValueError(f'job.json files[{idx - 1}] 须为对象')
        lpath = _opt_str(row.get('localPath'), field='localPath')
        fname = _opt_str(row.get('filename'), field='filename')
        if not lpath and not fname:
            raise ValueError(f'job.json files[{idx - 1}] 缺少 localPath 与 filename')
        mround = row.get('materialRound') if type(row.get('materialRound')) is int else None
        d_sha = _norm_sha(row.get('sha256'), field='job.files.sha256') if row.get('sha256') else None
        resolved, rel_posix = resolve_bounded(lpath or f'inputs/{fname}', 'files', idx - 1)
        display = Path(fname or resolved.name).name
        entries.append(dict(inputId=alloc_id(rel_posix, mround, idx, d_sha), role='companion', displayName=display,
                            localPath=rel_posix, resolvedPath=resolved, declaredSHA256=d_sha, materialRound=mround))

    for field_name, role in (('supplements', 'companion'), ('baselineFiles', 'baseline'), ('annotationFiles', 'annotation')):
        raw_items = job_data.get(field_name)
        pairs = list(raw_items.items()) if isinstance(raw_items, dict) else ([(None, v) for v in raw_items] if isinstance(raw_items, list) else [])
        for aux_idx, (kname, val) in enumerate(pairs):
            lpath = fname = d_sha = None
            mround = None
            is_bare_str = False
            if isinstance(val, str) and val.strip():
                lpath, fname, is_bare_str = val.strip(), Path(val.strip()).name, True
            elif isinstance(val, dict):
                lpath = _opt_str(val.get('localPath') or val.get('path'), field=f'{role}.path')
                fname = _opt_str(val.get('filename') or val.get('name') or (str(kname) if kname else None), field=f'{role}.name')
                d_sha = _norm_sha(val.get('sha256'), field=f'{role}.sha256') if val.get('sha256') else None
                mround = val.get('materialRound') if type(val.get('materialRound')) is int else None
            if not lpath:
                continue
            if (field_name == 'baselineFiles' and is_bare_str and not Path(lpath).is_absolute()
                    and '/' not in lpath and '\\' not in lpath and (root_resolved / 'baseline').is_dir()):
                lpath = f'baseline/{lpath}'
            resolved, rel_posix = resolve_bounded(lpath, field_name, aux_idx)
            display = Path(fname or resolved.name).name
            entries.append(dict(inputId=alloc_id(rel_posix, mround, len(entries) + 1, d_sha), role=role,
                                displayName=display, localPath=rel_posix, resolvedPath=resolved,
                                declaredSHA256=d_sha, materialRound=mround))
    return entries


def _lookup_expected_extra(exp_dig: dict[str, Any], raw_path: str, resolved: Path, idx: int) -> Any:
    """Resolve expected digest entry by stable raw-path key first so symlink retargets or dedupe cannot bypass checks (F6)."""
    exp_raw = exp_dig.get('extraInputsByRawPath')
    if isinstance(exp_raw, dict):
        if raw_path in exp_raw:
            return exp_raw[raw_path]
        raise ValueError(f'expectedInputDigests 缺少输入条目 {raw_path}（TOCTOU）')
    exp_list = exp_dig.get('extraInputsList')
    if isinstance(exp_list, list):
        if idx < len(exp_list):
            return exp_list[idx]
        raise ValueError(f'expectedInputDigests.extraInputsList 缺少第 {idx} 项（TOCTOU）')
    exp_map = exp_dig.get('extraInputs')
    if isinstance(exp_map, dict) and exp_map:
        norm_map = {_norm_path_key(k): v for k, v in exp_map.items()}
        key = _norm_path_key(resolved)
        if key not in norm_map:
            raise ValueError(f'配套文件解析路径在请求摘要与快照之间发生变化（TOCTOU）：{resolved.name}')
        return norm_map[key]
    return None


def _verify_expected_tag(exp_tag: Any, *, actual_exists: bool, actual_readable: bool, actual_sha: str | None, label: str) -> None:
    if exp_tag is None:
        return
    if isinstance(exp_tag, dict):
        if exp_tag.get('missing') is True:
            if actual_exists:
                raise ValueError(f'{label} 在请求摘要时不存在、快照阶段变为存在（TOCTOU）')
            return
        if exp_tag.get('unreadable') is True:
            if actual_readable and actual_sha:
                raise ValueError(f'{label} 在请求摘要时不可读、快照阶段变为可读（TOCTOU）')
            return
        exp_sha = str(exp_tag.get('sha256') or '').strip().upper()
    else:
        exp_sha = str(exp_tag or '').strip().upper()
    if exp_sha and actual_sha != exp_sha:
        raise ValueError(f'{label} 在请求摘要与快照冻结之间发生内容变更（TOCTOU，期望={exp_sha}，实际={actual_sha}）')


def freeze_and_reconcile_round_inputs(
    source: Path, source_sha: str, primary_snap_path: Path, primary_size_bytes: int,
    step_out: Path, output_dir: Path, manifest: dict[str, Any],
) -> dict[str, Any]:
    """Snapshot job.json and companion inputs, reconcile round coverage, and enforce SHA-bound review status."""
    snap_dir = output_dir / 'input-snapshots'
    snap_dir.mkdir(parents=True, exist_ok=True)
    exp_dig = manifest.get('expectedInputDigests') or {}

    jm_raw, job_snap_rel, job_snap_sha = manifest.get('jobManifest'), None, None
    manifest_entries: list[dict[str, Any]] = []
    manifest_valid, manifest_issue, manifest_ctx = False, None, []
    exp_job = exp_dig.get('jobManifest')
    if jm_raw:
        jm_path = Path(jm_raw)
        if jm_path.is_file():
            jm_snap = snap_dir / 'job-manifest.json'
            try:
                job_snap_sha, _ = _copy_readonly_snapshot(jm_path.resolve(), jm_snap)
            except _SourceUnreadableError as exc:
                _verify_expected_tag(exp_job, actual_exists=True, actual_readable=False, actual_sha=None, label='job.json')
                manifest_issue = f'指定的 job.json 无法读取（{exc}）'
            else:
                _verify_expected_tag(exp_job, actual_exists=True, actual_readable=True, actual_sha=job_snap_sha, label='job.json')
                job_snap_rel = jm_snap.relative_to(output_dir).as_posix()
                try:
                    jdata = read(jm_snap)
                    if not isinstance(jdata, dict):
                        raise ValueError('job.json 顶层须为对象')
                    manifest_entries = _parse_job_manifest_entries(jdata, jm_path.resolve().parent)
                    manifest_valid = True
                    manifest_ctx = [k for k in ('requirements', 'notes', 'clarifications', 'messages', 'reply', 'chatContext') if jdata.get(k)]
                except (OSError, ValueError, TypeError) as exc:
                    manifest_issue = f'job.json 损坏或字段不可核对（{exc}）'
        else:
            _verify_expected_tag(exp_job, actual_exists=False, actual_readable=False, actual_sha=None, label='job.json')
            manifest_issue = f'指定的 job.json 不存在或不可读取：{jm_path.name}'
    else:
        manifest_issue = '未提供当轮 job.json 收件总账'

    source_key = _norm_path_key(source)
    p_idx = next((i for i, e in enumerate(manifest_entries) if _norm_path_key(e['resolvedPath']) == source_key), None)
    if p_idx is None:
        p_idx = next((i for i, e in enumerate(manifest_entries)
                      if e.get('declaredSHA256') == source_sha and Path(e['displayName']).suffix.lower() == '.dwg'), None)

    covered_manifest_idx: set[int] = set()
    claimed_manifest_idx: set[int] = set()
    used_ids: set[str] = set()
    primary_id, primary_round = f'primary:00:{source.name}', None
    if p_idx is not None:
        pm = manifest_entries[p_idx]
        if pm.get('declaredSHA256') and pm['declaredSHA256'] != source_sha:
            raise ValueError(f"主图 DWG 快照摘要与 job.json 声明不符（声明={pm['declaredSHA256']}，实际={source_sha}）")
        covered_manifest_idx.add(p_idx)
        claimed_manifest_idx.add(p_idx)
        primary_id, primary_round = pm['inputId'], pm.get('materialRound')
    used_ids.add(primary_id)

    # F2: Primary DWG snapshotPath points strictly to the frozen read-only DWG copy matching snapshotSHA256 & sizeBytes
    round_inputs: list[dict[str, Any]] = [dict(
        inputId=primary_id, role='primary_dwg', displayName=source.name, materialRound=primary_round,
        fileExists=True, omittedFromCall=False,
        snapshotPath=primary_snap_path.relative_to(output_dir).as_posix(),
        snapshotSHA256=source_sha, sizeBytes=primary_size_bytes, reviewStatus='reviewed_full',
        reviewedScope='主 DWG 全模型原生体检（冻结主图快照 + survey.json + list-*.txt + receipt.json）',
        unreviewedScope=None,
        reviewEvidence=f'{step_out.name}/receipt.json + {step_out.name}/survey.json', reason=None,
        _resolvedPathKey=source_key, _callerClaimedSHA=source_sha,
        _manifestPathKey=_norm_path_key(manifest_entries[p_idx]['resolvedPath']) if p_idx is not None else None,
    )]

    # F6: Pre-verify EVERY claimed raw input in expectedInputDigests.extraInputsByRawPath BEFORE dedupe effects!
    exp_raw_map = exp_dig.get('extraInputsByRawPath') if isinstance(exp_dig, dict) else None
    if isinstance(exp_raw_map, dict):
        for raw_claim, exp_claim_tag in exp_raw_map.items():
            cp = Path(raw_claim)
            c_exists = cp.is_file()
            c_readable, c_sha = False, None
            if c_exists:
                try:
                    c_sha = digest(cp.resolve())
                    c_readable = True
                except OSError:
                    c_readable = False
            _verify_expected_tag(
                exp_claim_tag, actual_exists=c_exists, actual_readable=c_readable, actual_sha=c_sha,
                label=f'请求配套输入 {cp.name}',
            )

    snap_counter = 1
    for extra_idx, extra in enumerate(manifest.get('extraInputs') or []):
        raw_extra_path = extra['path']
        eresolved = Path(raw_extra_path).resolve()
        ekey = _norm_path_key(eresolved)
        exp_tag = _lookup_expected_extra(exp_dig, raw_extra_path, eresolved, extra_idx) if exp_dig else None

        # F1/F6: Check manifest identity across ALL manifest entries symmetrically, disambiguating same-path rows by explicit inputId
        any_id_idx = next((i for i, m in enumerate(manifest_entries) if extra.get('inputId') and m['inputId'] == extra['inputId']), None)
        path_matches = [i for i, m in enumerate(manifest_entries) if _norm_path_key(m['resolvedPath']) == ekey]
        if any_id_idx is not None:
            if path_matches and any_id_idx not in path_matches:
                raise ValueError(
                    f"配套文件 {raw_extra_path} 路径命中总账 {manifest_entries[path_matches[0]]['inputId']}，"
                    f"却显式指定了不同总账 inputId={extra['inputId']}，拒绝错配绑定"
                )
            if any_id_idx in claimed_manifest_idx:
                raise ValueError(f"总账 inputId={extra['inputId']} 已被其他输入占用，禁止重复绑定")
            path_cand_idx = any_id_idx if any_id_idx in path_matches else None
        elif path_matches:
            if len(path_matches) > 1:
                ids_txt = ', '.join(manifest_entries[i]['inputId'] for i in path_matches)
                raise ValueError(f'配套文件 {raw_extra_path} 对应多条同路径总账记录（{ids_txt}），须显式指定 inputId 消歧')
            if path_matches[0] in claimed_manifest_idx:
                raise ValueError(f"总账条目 {manifest_entries[path_matches[0]]['inputId']} 已被其他输入占用，禁止重复绑定")
            path_cand_idx = path_matches[0]
        else:
            path_cand_idx = None
        if ekey == source_key:
            raise ValueError(f'主图 DWG 已作为主输入绑定，禁止在 extraInputs 中重复传入：{raw_extra_path}')

        exists = eresolved.is_file()
        readable = False
        snap_rel = snap_sha = size_bytes = None
        read_err: str | None = None
        disp_hint = manifest_entries[path_cand_idx]['displayName'] if path_cand_idx is not None else eresolved.name
        if exists:
            snap_file = snap_dir / _safe_snap_name(snap_counter, disp_hint)
            try:
                snap_sha, size_bytes = _copy_readonly_snapshot(eresolved, snap_file)
                snap_counter += 1
                readable = True
                snap_rel = snap_file.relative_to(output_dir).as_posix()
            except _SourceUnreadableError as exc:
                snap_file.unlink(missing_ok=True)
                read_err = f'文件存在但无法读取（{exc}）'
                _verify_expected_tag(exp_tag, actual_exists=True, actual_readable=False, actual_sha=None, label=f'配套文件 {eresolved.name}')
            else:
                _verify_expected_tag(exp_tag, actual_exists=True, actual_readable=True, actual_sha=snap_sha, label=f'配套文件 {eresolved.name}')
        else:
            _verify_expected_tag(exp_tag, actual_exists=False, actual_readable=False, actual_sha=None, label=f'配套文件 {eresolved.name}')

        # F1: Verify manifest identity (same path OR trusted declaredSHA256 match) AND successful readable snapshot
        midx: int | None = None
        if path_cand_idx is not None:
            midx = path_cand_idx
            mrow_tmp = manifest_entries[midx]
            if readable and mrow_tmp.get('declaredSHA256') and mrow_tmp['declaredSHA256'] != snap_sha:
                raise ValueError(f"配套文件 {mrow_tmp['inputId']} 快照摘要与 job.json 声明不符（声明={mrow_tmp['declaredSHA256']}，实际={snap_sha}）")
        elif any_id_idx is not None:
            mrow_tmp = manifest_entries[any_id_idx]
            if not readable or not mrow_tmp.get('declaredSHA256') or mrow_tmp['declaredSHA256'] != snap_sha:
                raise ValueError(
                    f"配套文件 {raw_extra_path} 指定了总账 inputId={mrow_tmp['inputId']}，但路径不同且缺少匹配的 job.json 声明 SHA-256，禁止冒充覆盖"
                )
            midx = any_id_idx

        mrow = manifest_entries[midx] if midx is not None else None
        if midx is not None:
            claimed_manifest_idx.add(midx)
            if readable and snap_sha is not None:
                covered_manifest_idx.add(midx)

        mround = extra.get('materialRound') if extra.get('materialRound') is not None else (mrow.get('materialRound') if mrow else None)
        display = mrow['displayName'] if mrow else eresolved.name
        # F1: Always prefer verified manifest inputId when matched to a manifest row!
        cand_id = mrow['inputId'] if mrow else (extra.get('inputId') or f"round{mround if mround is not None else 0}:{extra_idx + 1:02d}:{display}")
        suffix = (snap_sha or '')[:8].lower() or f'{extra_idx + 1:02d}'
        while cand_id in used_ids:
            cand_id, suffix = f'{cand_id}:{suffix}', f'{len(used_ids):02d}'
        used_ids.add(cand_id)

        eff_st = extra.get('reviewStatus') or 'unreviewed'
        if not readable:
            if eff_st in ('reviewed_full', 'reviewed_partial'):
                raise ValueError(f'文件不可读或不存在但被标记为 {eff_st}：{cand_id}')
            eff_st = 'unreadable'
        # F17: Preserve manifest role (baseline/annotation) unless caller explicitly specified role
        eff_role = extra['role'] if extra.get('role') is not None else (mrow['role'] if mrow else 'companion')
        round_inputs.append(dict(
            inputId=cand_id, role=eff_role, displayName=display, materialRound=mround,
            fileExists=exists, omittedFromCall=False, snapshotPath=snap_rel, snapshotSHA256=snap_sha,
            sizeBytes=size_bytes, reviewStatus=eff_st, reviewedScope=extra.get('reviewedScope'),
            unreviewedScope=extra.get('unreviewedScope'), reviewEvidence=extra.get('reviewEvidence'),
            reason=extra.get('reason') or read_err or (None if readable else '文件不存在或不可读取'),
            _resolvedPathKey=ekey, _callerClaimedSHA=extra.get('snapshotSHA256'),
            _callerInputId=extra.get('inputId'),
            _manifestPathKey=_norm_path_key(mrow['resolvedPath']) if mrow else None,
        ))

    # F7: Do NOT copy/hash unrequested omitted manifest files from disk; report them strictly as omittedFromCall!
    for midx, mrow in enumerate(manifest_entries):
        if midx in claimed_manifest_idx:
            continue
        round_inputs.append(dict(
            inputId=mrow['inputId'], role=mrow['role'], displayName=mrow['displayName'], materialRound=mrow.get('materialRound'),
            fileExists=None, omittedFromCall=True, snapshotPath=None, snapshotSHA256=None,
            declaredSHA256=mrow.get('declaredSHA256'), sizeBytes=None,
            reviewStatus='unreviewed', reviewedScope=None, unreviewedScope='整份文件未被调用方纳入本轮体检输入',
            reviewEvidence=None, reason='当轮 job.json 已登记但调用方漏传该附件（omittedFromCall），本轮未读取或复制',
            _resolvedPathKey=_norm_path_key(mrow['resolvedPath']), _callerClaimedSHA=None,
        ))

    by_id_map = {r['inputId']: r for r in round_inputs}
    # F1: Register verified, conflict-free caller inputId aliases so reviewRecords can look up by caller ID
    alias_owners: dict[str, list[dict[str, Any]]] = {}
    for r in round_inputs:
        cid = r.get('_callerInputId')
        if cid and cid not in by_id_map:
            alias_owners.setdefault(cid, []).append(r)
    for cid, owners in alias_owners.items():
        if len(owners) == 1:
            by_id_map[cid] = owners[0]
    by_path_map = {r['_resolvedPathKey']: r for r in round_inputs}
    # F1 (Round 5): For SHA-verified copies matched to a manifest row, also index the manifest original path
    # without shadowing any other entry's own path.
    for r in round_inputs:
        mkey = r.get('_manifestPathKey')
        if mkey and mkey not in by_path_map:
            by_path_map[mkey] = r
    for rec in manifest.get('reviewRecords') or []:
        id_target = by_id_map.get(rec['inputId']) if rec.get('inputId') else None
        path_target = by_path_map.get(_norm_path_key(rec['path'])) if rec.get('path') else None
        if rec.get('inputId') and rec.get('path'):
            if id_target is None or path_target is None or id_target is not path_target:
                raise ValueError(
                    f"reviewRecords 冲突：inputId={rec['inputId']} 与 path={rec['path']} 未指向同一已登记输入"
                )
        target = id_target or path_target
        if target is None:
            raise ValueError(f"reviewRecords 目标未匹配任何已登记输入：{rec.get('inputId') or rec.get('path')}")
        if target.get('omittedFromCall'):
            raise ValueError(f"漏传附件 {target['inputId']} 禁止通过 reviewRecords 宣称已审阅")
        if target['role'] == 'primary_dwg' and rec['reviewStatus'] != 'reviewed_full':
            raise ValueError('主 DWG 已由原生 survey 全量体检，reviewRecords 不得降级其状态')
        if (target['reviewStatus'] in ('reviewed_full', 'reviewed_partial') and target['_callerClaimedSHA']
                and rec.get('snapshotSHA256') and target['_callerClaimedSHA'] != rec['snapshotSHA256']):
            raise ValueError(f"输入 {target['inputId']} 的 extraInputs 与 reviewRecords snapshotSHA256 冲突")
        target['reviewStatus'] = rec['reviewStatus']
        if rec['reviewStatus'] == 'reviewed_full':
            target['unreviewedScope'] = None
        elif rec['reviewStatus'] in ('unreviewed', 'unreadable'):
            target['reviewedScope'] = None
            target['reviewEvidence'] = None
            target['_callerClaimedSHA'] = None
        for k in ('reviewedScope', 'unreviewedScope', 'reviewEvidence', 'reason'):
            if rec.get(k) is not None:
                target[k] = rec[k]
        if rec.get('snapshotSHA256') is not None:
            target['_callerClaimedSHA'] = rec['snapshotSHA256']

    bound_reviewed, unread_items = [], []
    for row in round_inputs:
        st = row['reviewStatus']
        if st in ('reviewed_full', 'reviewed_partial'):
            claimed = row.get('_callerClaimedSHA')
            if not row['fileExists'] or not row['snapshotSHA256']:
                raise ValueError(f"文件 {row['inputId']} 无有效冻结快照，禁止标记为 {st}")
            if not claimed or claimed.upper() != row['snapshotSHA256'].upper():
                raise ValueError(f"审阅记录 {row['inputId']} 缺少或失配 snapshotSHA256（声明={claimed}，冻结快照={row['snapshotSHA256']}），拒绝纳入已审阅范围")
            if not row.get('reviewEvidence'):
                raise ValueError(f"审阅记录 {row['inputId']} 缺少 reviewEvidence，拒绝纳入已审阅范围")
            row['reviewedScope'] = row.get('reviewedScope') or ('部分内容已审阅（详见 reviewEvidence）' if st == 'reviewed_partial' else '全文/全量已基于冻结快照审阅')
            if st == 'reviewed_partial':
                row['unreviewedScope'] = row.get('unreviewedScope') or '除已审阅范围外其余内容尚未审阅'
            bound_reviewed.append({**{k: row[k] for k in ('inputId', 'role', 'displayName', 'materialRound', 'snapshotSHA256', 'reviewStatus', 'reviewedScope', 'reviewEvidence')}, 'shortSHA256': row['snapshotSHA256'][:8]})
            if st == 'reviewed_partial':
                unread_items.append(dict(inputId=row['inputId'], displayName=row['displayName'], reviewStatus='reviewed_partial', omittedFromCall=False,
                                         snapshotSHA256=row['snapshotSHA256'], unreviewedScope=row['unreviewedScope'], reason=row.get('reason') or '仅部分审阅，未审部分不在本轮结论承诺范围内'))
        else:
            row['unreviewedScope'] = row.get('unreviewedScope') or ('整份文件内容未解析/未审阅' if st == 'unreviewed' else '文件不可读或缺失')
            unread_items.append(dict(inputId=row['inputId'], displayName=row['displayName'], reviewStatus=st, omittedFromCall=bool(row.get('omittedFromCall')),
                                     snapshotSHA256=row['snapshotSHA256'], unreviewedScope=row['unreviewedScope'],
                                     reason=row.get('reason') or ('仅冻结快照并计算哈希，内容尚未解析' if st == 'unreviewed' else '文件不可读取')))

    uncovered_count = len(manifest_entries) - len(covered_manifest_idx)
    cov_status, cov_complete = (('unverified_no_manifest', False) if not manifest_valid
                                else (('incomplete_missing_manifest_files', False) if uncovered_count > 0 else ('complete', True)))
    if not manifest_valid:
        unread_items.append(dict(inputId='manifest:job.json', displayName='job.json', reviewStatus='manifest_missing', omittedFromCall=False,
                                 snapshotSHA256=job_snap_sha, unreviewedScope='未提供可核对的当轮收件总账，无法核验是否漏传当轮其他附件',
                                 reason=manifest_issue or '未提供可核对的当轮收件总账'))

    clean_inputs = [{k: v for k, v in r.items() if not k.startswith('_')} for r in round_inputs]
    scope = dict(
        roundInputCoverageStatus=cov_status, roundInputCoverageComplete=cov_complete, manifestIssue=manifest_issue,
        jobManifestSnapshotPath=job_snap_rel, jobManifestSHA256=job_snap_sha, manifestTextContextKeys=manifest_ctx,
        boundReviewedScopes=bound_reviewed, unreadOrUnavailableScope=unread_items, extraUnreadNotes=list(manifest.get('unreadScope') or []),
        reviewedFileDigests=sorted({b['snapshotSHA256'] for b in bound_reviewed}),
        futureSupplementBoundary='本确认清单仅绑定上述已审阅文件冻结快照 SHA-256 及已审范围；后续轮次新增、替换或补充的任何文件（含新指纹 DWG/PDF/SKP/说明）须按新指纹重新体检与核对。',
    )
    return dict(roundInputCoverageStatus=cov_status, roundInputCoverageComplete=cov_complete, roundInputs=clean_inputs, confirmationScope=scope)


def write_intake_run_receipt(
    output_dir: Path, *, run_id: str, source: Path, source_sha: str, step_out: Path,
    survey_receipt_path: Path, round_binding: dict[str, Any], inputs_manifest_path: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Write receipt-driven artifact manifest `intake-run-receipt.json` with SHA-256 for every product."""
    products: dict[str, dict[str, str]] = {}
    for name in RECEIPT_PRODUCTS:
        p = output_dir / name
        if not p.is_file():
            raise FileNotFoundError(f'缺少体检产物 {name}：{p}')
        products[name] = {'path': str(p.resolve()), 'sha256': digest(p)}
    has_mf = bool(inputs_manifest_path and inputs_manifest_path.is_file())
    receipt = dict(
        contract=INTAKE_RECEIPT_CONTRACT, runId=run_id, source=str(source.resolve()), sourceSHA256=source_sha,
        outputDirectory=str(output_dir.resolve()), surveyDirectory=str(step_out.resolve()),
        surveyJson=str((step_out / 'survey.json').resolve()), surveyReceiptPath=str(survey_receipt_path.resolve()),
        surveyReceiptSHA256=digest(survey_receipt_path),
        inputsManifestPath=str(inputs_manifest_path.resolve()) if has_mf else None,
        inputsManifestSHA256=digest(inputs_manifest_path) if has_mf else None,
        roundInputCoverageStatus=round_binding['roundInputCoverageStatus'],
        roundInputCoverageComplete=round_binding['roundInputCoverageComplete'],
        products=products,
    )
    receipt_path = output_dir / 'intake-run-receipt.json'
    write_new(receipt_path, receipt)
    return receipt_path, receipt


def read_and_verify_intake_run_receipt(
    run_dir: Path, *, expected_source_sha: str | None = None, expected_run_id: str | None = None,
) -> dict[str, Any]:
    """Strictly verify `intake-run-receipt.json`, runId, survey receipt + list-*.txt, outer products, and frozen snapshots (F8, F14)."""
    run_root = Path(run_dir).resolve()
    receipt_path = run_root / 'intake-run-receipt.json'
    if not receipt_path.is_file():
        raise FileNotFoundError(f'缺少体检运行回执 intake-run-receipt.json：{receipt_path}')
    receipt = read(receipt_path)
    if not isinstance(receipt, dict) or receipt.get('contract') != INTAKE_RECEIPT_CONTRACT:
        raise ValueError(f'体检运行回执 contract 无效：{receipt_path}')
    if expected_run_id and str(receipt.get('runId') or '').strip() != str(expected_run_id).strip():
        raise ValueError(f"体检运行回执 runId 与本次认领不符（回执={receipt.get('runId')}，预期={expected_run_id}）")
    source_sha = str(receipt.get('sourceSHA256') or '').strip().upper()
    if not source_sha or not _SHA256_RE.fullmatch(source_sha):
        raise ValueError('体检运行回执缺少合法 sourceSHA256')
    if expected_source_sha and source_sha != str(expected_source_sha).strip().upper():
        raise ValueError(f'体检运行回执 sourceSHA256 与预期不符（回执={source_sha}，预期={expected_source_sha}）')

    srec_path = Path(str(receipt.get('surveyReceiptPath') or '')).resolve()
    if not srec_path.is_file() or not srec_path.is_relative_to(run_root) or digest(srec_path) != str(receipt.get('surveyReceiptSHA256') or '').upper():
        raise ValueError('体检运行回执指向的 survey receipt.json 缺失、越界或指纹不符')
    srec, sjson = read(srec_path), Path(str(receipt.get('surveyJson') or '')).resolve()
    if not sjson.is_file() or not sjson.is_relative_to(run_root) or srec.get('sourceSHA256') != source_sha or (srec.get('products') or {}).get('survey.json') != digest(sjson):
        raise ValueError('survey.json 缺失、越界或与 survey receipt.json 指纹不符')
    # F8: Re-verify list-*.txt completeness and SHA-256 against survey receipt.json!
    step_out = srec_path.parent
    s_products = srec.get('products') if isinstance(srec.get('products'), dict) else {}
    disk_lists = sorted(p.name for p in step_out.glob('list-*.txt') if p.is_file())
    rec_lists = sorted(k for k in s_products if k.startswith('list-') and k.endswith('.txt'))
    if disk_lists != rec_lists:
        raise ValueError(f'list-*.txt 产物集合与 survey receipt.json 不一致（磁盘={len(disk_lists)}，回执={len(rec_lists)}）')
    for lname in disk_lists:
        if str(s_products.get(lname) or '').strip().upper() != digest(step_out / lname):
            raise ValueError(f'{lname} 摘要与 survey receipt.json 不一致')

    products = receipt.get('products')
    if not isinstance(products, dict):
        raise ValueError('体检运行回执缺少 products')
    for name in RECEIPT_PRODUCTS:
        entry = products.get(name)
        if not isinstance(entry, dict) or not entry.get('path') or not entry.get('sha256'):
            raise ValueError(f'体检运行回执缺少产物登记：{name}')
        p = Path(str(entry['path'])).resolve()
        if not p.is_file() or not p.is_relative_to(run_root) or digest(p) != str(entry['sha256']).upper():
            raise ValueError(f'体检产物缺失、越界或摘要失配：{name}')

    # F8: Re-verify every frozen snapshot registered in intake-summary.json (primary DWG + companions + job.json snapshot)
    summary_data = read(Path(products['intake-summary.json']['path']))
    for row in summary_data.get('roundInputs') or []:
        spath = row.get('snapshotPath')
        ssha = str(row.get('snapshotSHA256') or '').strip().upper()
        if spath:
            resolved_snap = (run_root / spath).resolve()
            if not resolved_snap.is_file() or not resolved_snap.is_relative_to(run_root):
                raise ValueError(f"输入快照文件缺失或越界：{row.get('inputId')} -> {spath}")
            if not ssha or digest(resolved_snap) != ssha:
                raise ValueError(f"输入快照指纹失配：{row.get('inputId')} -> {spath}")
    scope = summary_data.get('confirmationScope') or {}
    jm_snap = scope.get('jobManifestSnapshotPath')
    jm_sha = str(scope.get('jobManifestSHA256') or '').strip().upper()
    if jm_snap:
        resolved_jm = (run_root / jm_snap).resolve()
        if not resolved_jm.is_file() or not resolved_jm.is_relative_to(run_root) or (jm_sha and digest(resolved_jm) != jm_sha):
            raise ValueError(f'job.json 冻结快照缺失、越界或指纹失配：{jm_snap}')
    return receipt
