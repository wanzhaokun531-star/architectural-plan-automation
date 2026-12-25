"""Read the original DWG independently and admit only survey-reconciled native results."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

from owned_plan_host import default_cache_runs_dir
from plan_runtime_identity import digest, read, read_machine, write_new


CACHE_CONTRACT = "plan.p0-original-cache.v1"
REQUIRED_SCHEMA_VERSION = 2


class OriginalReadbackError(ValueError):
    """The original DWG could not be read with its native object population intact."""


def _font_digests(workspace: Path | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if workspace is None:
        return out
    machine = Path(workspace) / "host/machine.json"
    if not machine.is_file():
        return out
    try:
        cfg = read_machine(machine)
    except (OSError, ValueError):
        return out
    for name, fpath in sorted((cfg.get("fonts") or {}).items()):
        if isinstance(fpath, str) and fpath and Path(fpath).is_file():
            out[name] = digest(fpath)
    return out


def _host_binary_digests(workspace: Path | None) -> dict[str, str] | None:
    """Hash host binaries configured in host/machine.json; return None if configured binaries are missing/unreadable."""
    out: dict[str, str] = {}
    if workspace is None:
        return out
    machine = Path(workspace) / "host/machine.json"
    if not machine.is_file():
        return out
    try:
        cfg = read(machine)
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    for key in ("acadPath", "supportComponent"):
        if key not in cfg:
            continue
        raw = cfg.get(key)
        if not isinstance(raw, str) or not raw.strip():
            return None
        target = Path(raw.strip())
        if not target.is_file():
            return None
        try:
            out[key] = digest(target)
        except OSError:
            return None
    return out


def cache_root(workspace: Path | str) -> Path:
    return default_cache_runs_dir(workspace).parent / "p0-original-cache"


def compute_cache_key(source, skill_root, workspace=None):
    review_dll = Path(skill_root) / "tools/PlanDrawingReview.dll"
    ws_path = Path(workspace) if workspace else None
    host_bins = _host_binary_digests(ws_path)
    if host_bins is None:
        raise OriginalReadbackError("宿主关键二进制缺失或不可读，禁用原图缓存")
    manifest = {
        "contract": CACHE_CONTRACT,
        "readbackSchemaVersion": REQUIRED_SCHEMA_VERSION,
        "sourceSHA256": digest(source),
        "reviewDllSHA256": digest(review_dll),
        "rootSourceSHA256": digest(source),
        "scope": "all-modelspace",
        "readerRules": {rel:digest(Path(skill_root)/rel) for rel in
            ("native/p0_original_cache.py","assets/release-locks/default.json") if (Path(skill_root)/rel).is_file()},
        "fontDigests": _font_digests(ws_path),
        "hostBinaries": host_bins,
    }
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest().upper(), manifest


def _object_types(rows):
    result = {}
    for row in rows:
        handle, kind = row.get("handle"), row.get("type")
        if not (isinstance(handle, str) and handle.strip() and isinstance(kind, str) and kind.strip()):
            raise OriginalReadbackError("原图对象缺少句柄或原生类别")
        key = handle.strip().upper()
        if key in result:
            raise OriginalReadbackError(f"原图对象句柄重复 {key}")
        result[key] = kind
    return result


def validate_original_readback(source, survey, model, module_sha):
    """Compare independent readers by handle, including proxies and missing/extra rows."""
    from indoor_ac import reopened_model
    from p0_review import source_rows

    model = Path(model)
    try:
        originals = source_rows(survey, digest(source))
        native = reopened_model(model, source)
        if read(model.parent / "result.json").get("moduleSHA256") != module_sha:
            raise OriginalReadbackError("原图重开回执与当前校审 DLL 指纹不符")
        expected, actual = _object_types(originals), _object_types(native)
        incomplete = [(r["handle"], r.get("type"), r.get("layer"), r["dimensionReadError"])
                      for r in native if r.get("dimensionReadError") is not None]
        if incomplete:
            raise OriginalReadbackError(
                f"原图体检 {len(expected)} 个，回读 {len(actual)} 个对象，尺寸未完整读取 {len(incomplete)} 个。"
                f"保留逐项记录，禁止按完整结果缓存或签发。{incomplete[:8]}")
        proxies = [h for h, kind in actual.items() if kind in ("AcDbZombieEntity", "AcDbProxyEntity")]
        differences = [(h, expected.get(h), actual.get(h)) for h in sorted(expected.keys() | actual.keys())
                       if expected.get(h) != actual.get(h)]
        if differences or proxies:
            raise OriginalReadbackError(
                f"原图体检 {len(expected)} 个，独立重开 {len(actual)} 个。句柄或类别不符 {len(differences)} 个，"
                f"代理对象 {len(proxies)} 个。差异示例（句柄、原类别、读回类别）{differences[:8]}；代理示例 {proxies[:8]}")
        for row in native:
            if row["type"] != "TDbWall":
                continue
            widths = [row.get(k) for k in ("wallLeft", "wallRight")]
            ends = [row.get(k) for k in ("wallStart", "wallEnd")]
            if (any(not isinstance(p, list) or len(p) < 2 for p in ends)
                    or any(type(v) not in (float, int) or not math.isfinite(v)
                           for v in widths + [v for p in ends for v in p[:2]])):
                raise OriginalReadbackError(f"原墙 {row['handle']} 缺可复核的原生端点或左右宽")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        if isinstance(error, OriginalReadbackError):
            raise
        raise OriginalReadbackError(f"原图回执或原生数据不可核对：{error}") from error


def _cache_enabled():
    return os.environ.get("PLAN_DISABLE_P0_ORIGINAL_CACHE", "").strip().lower() not in ("1", "true", "yes")


def _copy_readback(src, staged):
    """The receipt is usable only with its complete, verified native readback."""
    shutil.copyfile(src / "result.json", staged / "result.json")
    products = read(staged / "result.json").get("products")
    expected = ("model.jsonl", "layouts.json", "textstyles.json", "paper.json")
    if not isinstance(products, dict) or set(products) != set(expected):
        raise OriginalReadbackError("原图缓存回执的产物清单不完整或不支持")
    for name in expected:
        target = staged / name
        shutil.copyfile(src / name, target)
        if digest(target) != products[name]:
            raise OriginalReadbackError(f"原图缓存产物指纹不符 {name}")
    return staged / "model.jsonl"


def lookup_cached_p0_original(source, skill_root, workspace, dest_dir, survey):
    """A validated original receipt is mandatory even for entries produced by older versions."""
    if not _cache_enabled():
        return None
    if _host_binary_digests(Path(workspace) if workspace else None) is None:
        return None
    key, manifest = compute_cache_key(source, skill_root, workspace)
    entry = cache_root(workspace) / key
    if not entry.is_dir():
        return None
    dest = Path(dest_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        meta = read(entry / "cache-entry.json")
        if (meta.get("contract") != CACHE_CONTRACT or meta.get("cacheKey") != key
                or meta.get("manifest") != manifest):
            raise OriginalReadbackError("原图缓存清单与当前源图、模块或资源不符")
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".p0-cache-") as temp:
            staged = Path(temp) / "read"
            staged.mkdir()
            model = _copy_readback(entry, staged)
            if digest(model) != meta.get("modelSHA256"):
                raise OriginalReadbackError("原图缓存模型指纹不符")
            validate_original_readback(source, survey, model, manifest["reviewDllSHA256"])
            write_new(staged / "p0-original-cache-hit.json", dict(cacheHit=True, cacheKey=key,
                      modelSHA256=meta["modelSHA256"], surveySHA256=digest(survey), manifest=manifest))
            staged.rename(dest)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise OriginalReadbackError(f"原图缓存不可用 {entry}：{error}") from error
    return dest / "model.jsonl"


def store_cached_p0_original(source, skill_root, workspace, model_jsonl, survey):
    """Publish a validated native model and its own receipt as one cache entry."""
    if not _cache_enabled():
        return None
    if _host_binary_digests(Path(workspace) if workspace else None) is None:
        return None
    key, manifest = compute_cache_key(source, skill_root, workspace)
    model_jsonl = Path(model_jsonl)
    root = cache_root(workspace)
    root.mkdir(parents=True, exist_ok=True)
    entry = root / key
    with tempfile.TemporaryDirectory(dir=root, prefix=".p0-write-") as temp:
        staged = Path(temp) / "read"
        staged.mkdir()
        model = _copy_readback(model_jsonl.parent, staged)
        validate_original_readback(source, survey, model, manifest["reviewDllSHA256"])
        meta = dict(contract=CACHE_CONTRACT, cacheKey=key, manifest=manifest,
                    modelSHA256=digest(model), surveySHA256=digest(survey))
        write_new(staged / "cache-entry.json", meta)
        # Preserve any previously rejected entry for diagnosis. Readers verify their own copy.
        if entry.exists():
            try:
                entry.rename(root / f".previous-{key}-{uuid.uuid4().hex}")
            except FileNotFoundError:
                pass
        try:
            staged.rename(entry)
        except FileExistsError:
            # Another reader published first. Future lookups still check the entire entry.
            return None
    return meta


def capture_validated_original(source, skill_root, workspace, dest_dir, survey, capture):
    """Never expose a failed attempt at the path consumed by the independent perimeter check."""
    destination = Path(dest_dir)
    rejected = []
    details = destination.with_name(destination.name + "-readback.json")
    try:
        cached = lookup_cached_p0_original(source, skill_root, workspace, destination, survey)
    except OriginalReadbackError as error:
        rejected.append(dict(origin="cache", detail=str(error)))
        cached = None
    if cached is not None:
        return cached
    module_sha = digest(Path(skill_root) / "tools/PlanDrawingReview.dll")
    for attempt in range(len(rejected) + 1, 3):
        capture_dir = destination.with_name(f"{destination.name}-attempt-{attempt}")
        try:
            capture(source, capture_dir)
            model = capture_dir / "model.jsonl"
            validate_original_readback(source, survey, model, module_sha)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            rejected.append(dict(origin="fresh", directory=capture_dir.name, detail=str(error)))
            continue
        capture_dir.rename(destination)
        model = destination / "model.jsonl"
        try:
            store_cached_p0_original(source, skill_root, workspace, model, survey)
        except (OSError, ValueError, AttributeError):
            # Cache availability cannot invalidate independently checked, local evidence.
            pass
        write_new(details, dict(accepted=True, rejected=rejected, modelSHA256=digest(model),
                                surveySHA256=digest(survey)))
        return model
    write_new(details, dict(accepted=False, rejected=rejected, surveySHA256=digest(survey)))
    raise OriginalReadbackError("原图宿主读回故障；全新隔离重取后仍不能与冻结体检核对。"
                                + rejected[-1]["detail"] + f"。逐次证据见 {details.name}")
