"""Single-source plan typography & policy synchronizer/verifier (P2-1, A6 -> 2.5 mm)."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _format_num(val: float) -> str:
    f = float(val)
    if f.is_integer():
        return f"{f:.1f}"
    return f"{f:g}"


def derive_typography_tsv(standard_bytes: bytes) -> bytes:
    """Derive assets/annotation-template/typography.tsv deterministically from standard.json."""
    std = json.loads(standard_bytes.decode("utf-8-sig"))
    digest = _sha256_bytes(standard_bytes)
    lines = [f"PLANFONTS1 {digest}"]
    for s in std["finalTypographyPolicy"]["styles"]:
        lines.append(
            " ".join([
                "STYLE",
                str(s["name"]),
                str(s["font"]),
                str(s["bigFont"]),
                _format_num(float(s["heightMM"])),
                _format_num(float(s["width"])),
                _format_num(float(s["fixedHeight"])),
            ])
        )
    lines.append("END")
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def _apply_opening_height_to_rule_text(rule_id: str, text: str, height_mm: float, width: float) -> str:
    h_str = _format_num(height_mm)
    w_str = _format_num(width)
    model_h = int(round(height_mm * 100))
    if rule_id == "L08":
        out = text
        out = re.sub(r"纸面名义字高统一为\s*\d+(?:\.\d+)?\s*mm", f"纸面名义字高统一为 {h_str} mm", out)
        out = re.sub(r"宽度因子\d+(?:\.\d+)?", f"宽度因子{w_str}", out)
        out = re.sub(r"天正对象特性文字高度\d+(?:\.\d+)?、样式固定高度\d+(?:\.\d+)?",
                     f"天正对象特性文字高度{h_str}、样式固定高度{h_str}", out)
        out = re.sub(r"1:100毫米模型读回有效字高\d+", f"1:100毫米模型读回有效字高{model_h}", out)
        out = re.sub(r"TextHeight\s*必须为\s*\d+(?:\.\d+)?", f"TextHeight 必须为 {h_str}", out)
        out = re.sub(r"量取\s*\d+(?:\.\d+)?\s*mm\s*笔画", f"量取 {h_str} mm 笔画", out)
        return out
    if rule_id == "QA11":
        return re.sub(r"(按L08核_TCH_WINDOW、simplex加gbcbig、纸面)[\d.]+及宽[\d.]+",
                      lambda m: f"{m[1]}{h_str}及宽{w_str}", text)
    if rule_id == "TL04":
        out = text
        out = re.sub(r"所有项目纸面\d+(?:\.\d+)?mm", f"所有项目纸面{h_str}mm", out)
        out = re.sub(r"宽\d+(?:\.\d+)?", f"宽{w_str}", out)
        return out
    return text


def sync_all(skill_root: Path | str, *, apply: bool = False) -> dict[str, Any]:
    """Derive or verify typography.tsv, all-plan-rules.json, rule-catalog.tsv, and references/rule-index.md from standard.json."""
    skill = Path(skill_root).resolve()
    std_path = skill / "assets/annotation-template/standard.json"
    tsv_path = skill / "assets/annotation-template/typography.tsv"
    rules_path = skill / "assets/plan-policy/all-plan-rules.json"
    cat_path = skill / "assets/plan-policy/rule-catalog.tsv"
    idx_md_path = skill / "references/rule-index.md"

    std_bytes = std_path.read_bytes()
    std = json.loads(std_bytes.decode("utf-8-sig"))
    styles = {s["name"]: s for s in std["finalTypographyPolicy"]["styles"]}
    win = styles["_TCH_WINDOW"]
    h_mm = float(win["heightMM"])
    w_fac = float(win["width"])
    h_str = _format_num(h_mm)
    w_str = _format_num(w_fac)

    drifts: list[str] = []
    updated: list[str] = []

    # 1. typography.tsv derived from standard.json
    expected_tsv = derive_typography_tsv(std_bytes)
    cur_tsv = tsv_path.read_bytes() if tsv_path.is_file() else b""
    if cur_tsv.replace(b"\r\n", b"\n") != expected_tsv.replace(b"\r\n", b"\n"):
        drifts.append("assets/annotation-template/typography.tsv")
        if apply:
            tsv_path.write_bytes(expected_tsv)
            updated.append("assets/annotation-template/typography.tsv")

    # 2. all-plan-rules.json (L08 & TL04 + sections + reviewedTextSHA256)
    rules_raw = rules_path.read_bytes()
    master = json.loads(rules_raw.decode("utf-8-sig"))
    rules_changed = False
    updated_texts: dict[str, str] = {}
    for row in master.get("rules", []):
        rid = row.get("id")
        if rid in ("L08", "TL04", "QA11"):
            new_rule = _apply_opening_height_to_rule_text(rid, row["rule"], h_mm, w_fac)
            new_rev = _sha256_bytes(new_rule.encode("utf-8"))
            updated_texts[rid] = new_rule
            if row["rule"] != new_rule:
                row["rule"] = new_rule
                rules_changed = True
            exe = row.get("execution") or {}
            if exe.get("reviewedTextSHA256") != new_rev:
                exe["reviewedTextSHA256"] = new_rev
                rules_changed = True
            if rid == "L08" and isinstance(exe.get("verifiedScope"), str):
                new_scope = re.sub(r"实际高度\d+(?:\.\d+)?、宽\d+(?:\.\d+)?", f"实际高度{h_str}、宽{w_str}", exe["verifiedScope"])
                if exe["verifiedScope"] != new_scope:
                    exe["verifiedScope"] = new_scope
                    rules_changed = True
    for sec in master.get("sections", []):
        for blk in sec.get("blocks", []):
            if blk.get("kind") == "rule" and isinstance(blk.get("args"), list) and len(blk["args"]) == 2:
                rid = blk["args"][0]
                if rid in updated_texts and blk["args"][1] != updated_texts[rid]:
                    blk["args"][1] = updated_texts[rid]
                    rules_changed = True

    if rules_changed:
        drifts.append("assets/plan-policy/all-plan-rules.json")
        if apply:
            rules_out = (json.dumps(master, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            rules_path.write_bytes(rules_out)
            rules_raw = rules_out
            updated.append("assets/plan-policy/all-plan-rules.json")
    else:
        rules_raw = rules_path.read_bytes()

    # 3. rule-catalog.tsv derived header & revisions from all-plan-rules.json
    master_sha = _sha256_bytes(rules_raw)
    replacements = {}
    for row in master.get("rules", []):
        for old in (row.get("execution") or {}).get("replaces", []):
            replacements[old] = row["id"]
    meta_by_id = {}
    for row in master.get("rules", []):
        rid = row["id"]
        meta = row.get("execution") or {}
        rev = _sha256_bytes(row["rule"].encode("utf-8"))
        state = "retired" if rid in replacements else meta.get(
            "state", "paused" if row.get("section") == "12 散水与明沟规则保留但暂停" else "active"
        )
        action = meta.get("action", "unclassified")
        rev_dig = meta.get("reviewedTextSHA256")
        effective = "none" if state != "active" else ("changed" if rev_dig is not None and rev_dig != rev else action)
        meta_by_id[rid] = (state, effective, rev)
    cat_lines = cat_path.read_text("utf-8-sig").splitlines()
    new_cat_lines = []
    for idx, line in enumerate(cat_lines):
        parts = line.split()
        if idx == 0 and len(parts) == 2 and parts[0] == "PLANRULES1":
            new_cat_lines.append(f"PLANRULES1 {master_sha}")
        elif len(parts) == 5 and parts[0] == "RULE" and parts[1] in meta_by_id:
            st, eff, rev = meta_by_id[parts[1]]
            new_cat_lines.append(f"RULE {parts[1]} {st} {eff} {rev}")
        else:
            new_cat_lines.append(line)
    expected_cat = ("\n".join(new_cat_lines) + "\n").encode("utf-8")
    if cat_path.read_bytes().replace(b"\r\n", b"\n") != expected_cat:
        drifts.append("assets/plan-policy/rule-catalog.tsv")
        if apply:
            cat_path.write_bytes(expected_cat)
            updated.append("assets/plan-policy/rule-catalog.tsv")

    # 4. Sync references/rule-index.md
    if idx_md_path.is_file():
        orig_idx = idx_md_path.read_text("utf-8-sig")
        new_idx_lines = []
        for ln in orig_idx.splitlines():
            if ln.startswith("**L08**"):
                new_idx_lines.append(f"**L08**\u3000{updated_texts.get('L08', _apply_opening_height_to_rule_text('L08', ln, h_mm, w_fac))}")
            elif ln.startswith("**QA11**") and "QA11" in updated_texts:
                new_idx_lines.append(f"**QA11**　{updated_texts['QA11']}")
            elif ln.startswith("**TL04**"):
                new_idx_lines.append(f"**TL04**\u3000{updated_texts.get('TL04', _apply_opening_height_to_rule_text('TL04', ln, h_mm, w_fac))}")
            else:
                new_idx_lines.append(ln)
        new_idx = "\n".join(new_idx_lines) + ("\n" if orig_idx.endswith("\n") else "")
        if new_idx != orig_idx:
            drifts.append("references/rule-index.md")
            if apply:
                idx_md_path.write_text(new_idx, encoding="utf-8")
                updated.append("references/rule-index.md")

    return {
        "sourceOfTruth": "assets/annotation-template/standard.json",
        "openingCaptionHeightMM": h_mm,
        "openingCaptionWidthFactor": w_fac,
        "consistent": (not drifts) if not apply else True,
        "drifts": drifts,
        "updated": updated,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--skill", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--apply", action="store_true", help="Write synchronized derived policy files")
    p.add_argument("--check", action="store_true", help="Fail with exit code 2 if any derived file drifted")
    args = p.parse_args(argv)
    res = sync_all(args.skill, apply=args.apply)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if args.check and not res["consistent"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
