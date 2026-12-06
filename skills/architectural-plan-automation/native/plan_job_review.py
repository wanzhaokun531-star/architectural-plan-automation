"""Run source-bound drawing verification on a candidate before publication."""
import argparse
import csv
import json
import os
import shutil
import time
from pathlib import Path
from plan_drawing_scope import assess
from plan_runtime_identity import digest, read, write_new


def _matches_expected_walls(data, expected_walls, current_hash):
    if (
        not isinstance(data, dict)
        or data.get("contract") != "plan.final-wall-heights.v1"
        or data.get("savedReopened") is not True
        or data.get("verified") is not True
        or data.get("outputSHA256") != current_hash
        or data.get("unresolved")
    ):
        return False
    expected_map = {}
    for floor in expected_walls.get("floors", []):
        for wall in floor.get("walls", []):
            target = wall["height"] if wall.get("nativeLowWall") else floor["targetMM"]
            expected_map[(floor["component"], floor["floor"], wall["handle"])] = (
                target,
                bool(wall.get("nativeLowWall")),
            )
    if not expected_map:
        return False
    actual_rows = data.get("walls", [])
    if len(actual_rows) != len(expected_map):
        return False
    actual_map = {}
    for row in actual_rows:
        if row.get("issue"):
            return False
        protection = row.get("protectedFields") or {}
        if not protection or any(value != "verified" for value in protection.values()):
            return False
        key = (row.get("panel"), row.get("floor"), row.get("object"))
        if key in actual_map or key not in expected_map:
            return False
        exp_height, exp_low = expected_map[key]
        if (
            bool(row.get("nativeLowWall")) != exp_low
            or not isinstance(row.get("actualHeight"), (int, float))
            or abs(row["actualHeight"] - exp_height) > 0.01
            or not isinstance(row.get("targetHeight"), (int, float))
            or abs(row["targetHeight"] - exp_height) > 0.01
        ):
            return False
        actual_map[key] = True
    if set(actual_map) != set(expected_map):
        return False
    recorded_excluded = data.get("expected", {}).get("excludedWalls", [])
    expected_excluded = expected_walls.get("excludedWalls", [])
    return recorded_excluded == expected_excluded


def reusable_wall_readback(current, basis, directory, initial):
    """Reuse an already reopened same-version wall readback only when drawing & expectations match 100%."""
    if current != initial or not basis.get("wallHeights"):
        return None
    current_hash = digest(current)
    candidates = []
    sibling_gen = directory.parent / "generation"
    if sibling_gen.is_dir():
        candidates.extend(sorted(sibling_gen.rglob("storey-wall-height-readback.json"), key=lambda p: p.stat().st_mtime, reverse=True))
    if initial.parent.name == "publication" and (initial.parent.parent / "generation").is_dir():
        pub_gen = initial.parent.parent / "generation"
        if pub_gen != sibling_gen:
            candidates.extend(sorted(pub_gen.rglob("storey-wall-height-readback.json"), key=lambda p: p.stat().st_mtime, reverse=True))
    adjacent = initial.parent / "storey-wall-height-readback.json"
    if adjacent.is_file():
        candidates.append(adjacent)
    for path in candidates:
        try:
            data = read(path)
        except (OSError, ValueError):
            continue
        if _matches_expected_walls(data, basis["wallHeights"], current_hash):
            return path
    return None


def finish_documents(directory, current, source_drawing, expected_layouts, basis=None):
    import pymupdf
    plots = directory / "plots"
    receipt = read(plots / "result.json")
    if receipt["sourceSHA256"] != digest(current) or receipt["layouts"] != expected_layouts:
        raise ValueError("实打与最终图或应有图幅不符")
    path = directory / (source_drawing.stem + "_同版实打.pdf")
    if basis is not None:
        from plotted_caption_heights import check
        write_new(directory / "plotted-caption-heights.json", check(plots, basis, expected_layouts))
    with pymupdf.open() as merged:
        for i in range(len(expected_layouts)):
            page = plots / f"sheet-{i+1}.pdf"
            if digest(page) != receipt["products"][page.name]:
                raise ValueError("单幅 PDF 指纹不符")
            with pymupdf.open(page) as doc:
                if len(doc) != 1 or not doc[0].get_drawings():
                    raise ValueError("空白或多页布局实打")
                merged.insert_pdf(doc)
        groups = [n for n in range(1, merged.xref_length()) if merged.xref_get_key(n, "Type")[1] == "/OCG"]
        if groups:
            refs = " ".join(f"{n} 0 R" for n in groups)
            merged.xref_set_key(merged.pdf_catalog(), "OCProperties", f"<< /OCGs [{refs}] /D << /BaseState /ON /Order [{refs}] >> >>")
        merged.save(path, garbage=2, deflate=True)
    with pymupdf.open(path) as merged:
        for i, page in enumerate(merged):
            with pymupdf.open(plots / f"sheet-{i+1}.pdf") as doc:
                if page.get_pixmap().samples != doc[0].get_pixmap().samples:
                    raise ValueError("合并后实打内容变化")
    return path


def _is_legacy_route(workspace, source_sha):
    sha = str(source_sha or "").strip().upper()
    if not sha:
        return False
    for base in (Path(__file__).resolve().parents[1], Path(workspace)):
        routes_path = base / "assets/local-generation-routes.json"
        if routes_path.is_file():
            try:
                projects = read(routes_path).get("projects") or {}
                if sha in {str(k).upper() for k in projects}:
                    return True
            except (OSError, ValueError):
                pass
    return False


def historical_generation(source, lock_path, lock_sha, drawing, basis_path):
    if not lock_path:
        return False
    from plan_runtime_identity import compare, release_for, verify
    lock = read(lock_path)
    if lock.get('mode') != 'generate' or lock.get('entry') == lock.get('selected'):
        return False
    if not lock_sha or lock_sha != digest(lock_path):
        raise ValueError('历史复现缺少有效作业锁指纹')
    entry = Path(__file__).resolve().parents[1]
    selected, route = release_for(entry, source, 'generate')
    if (not route or Path(lock['entry']).resolve() != entry or Path(lock['selected']).resolve() != selected
            or selected == entry or lock.get('sourceSHA256') != digest(source)):
        raise ValueError('历史复现作业锁与当前原图或登记路线不符')
    verified = verify(lock_path)
    compare(read(entry / 'assets/release-locks' / (digest(source) + '.json'))['files'],
            verified['files'], '登记历史发行')
    compare(read(entry / 'assets/release-locks/default.json')['files'],
            verified['entryFiles'], '登记当前入口')
    job = Path(lock_path).resolve().parent
    staged = job / 'staged-candidate.json'
    if (Path(drawing).resolve().parent != job / 'publication' or not staged.is_file()
            or read(staged) != dict(lockSHA256=lock_sha, drawingSHA256=digest(drawing),
                basisSHA256=digest(basis_path), loadsSHA256=digest(job / 'native-loads.json'))):
        raise ValueError('历史复现须绑定本次已核宿主生成的暂存图及冻结复核依据')
    return True


def review(source, drawing, basis_path, directory, workspace, correct=False, layouts=(), final=False,
           basis_directory=None, *, ac_plot_check=False):
    from drawing_review_host import ReviewSession, run_review_step
    from functools import partial
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    basis = read(basis_path)
    if digest(source) != basis["sourceSHA256"]:
        raise ValueError("深化依据与原图不符")
    binding = directory / "source-basis.json"
    shutil.copyfile(basis_path, binding)
    if digest(binding) != digest(basis_path):
        raise ValueError("项目依据复制失败")
    basis = read(binding)
    if ac_plot_check:
        if correct or final:
            raise ValueError('空调只读实打不能与修图或整图终核合用')
        if not (basis.get('indoorAC') or {}).get('systems'):
            raise ValueError('空调只读实打需要已登记的机组和依据')
        if not basis.get('layouts') or (layouts and list(layouts) != basis['layouts']):
            raise ValueError('空调只读实打必须覆盖依据中的全部布局')
    current = Path(drawing).resolve(strict=True)
    p0 = None
    frozen_route = False
    if final:
        from p0_review import from_basis, locate_survey
        lock_path = os.environ.get('PLAN_DRAW_RELEASE_LOCK')
        frozen_route = historical_generation(source, lock_path, os.environ.get('PLAN_DRAW_RELEASE_SHA'),
                                             drawing, binding)
        if not frozen_route:
            original_basis = Path(basis_directory or Path(basis_path).parent) / Path(basis_path).name
            evidence, evidence_path = from_basis(basis, original_basis)
            survey = locate_survey(source, original_basis, basis, directory, workspace)
    initial = current
    started = time.time()
    repaired_notes = []
    from contextlib import ExitStack
    with ExitStack() as sessions:
        def open_reader():
            if ac_plot_check or (final and not frozen_route):
                return partial(run_review_step, workspace, allow_font=correct)
            return sessions.enter_context(ReviewSession(workspace, allow_font=correct)).execute
        capture_step = open_reader()
        capture = directory / "read-0"
        capture_step(current, capture)
        result = assess(capture, basis, source)
        write_new(directory / "checks-0.json", result)
        typography = {"opening-property-height", "opening-paper-height", "dimension-text-style-width"}
        if correct and typography.intersection(result["counts"]):
            # The writer and reader get separate CAD processes and documents.
            sessions.close()
            from source_plan_host import SourcePlanSession
            rows = [json.loads(line) for line in (capture / "model.jsonl").read_text("utf-8-sig").splitlines()]
            config = {"typographyOnly": True, "dimensionHandles": [
                r["handle"] for r in rows if r["type"] == "TDbDimension2"], "captions": [
                {"handle": r["handle"], "number": r["openingLabel"]} for r in rows
                if r["type"] == "TDbOpening" and r.get("openingLabel")]}
            repair_spec = directory / "typography-repair.json"
            write_new(repair_spec, config)
            repair_dir = directory / "typography-repair"
            with SourcePlanSession(workspace) as writer:
                writer.execute("repair", current, repair_dir, extra=[(repair_spec, "project-repair.json")])
            current = repair_dir / "candidate.dwg"
            capture_step = open_reader()
            capture = directory / "after-typography"
            capture_step(current, capture)
            result = assess(capture, basis, source)
            write_new(directory / "checks-after-typography.json", result)
            repaired_notes.append("尺寸样式宽度和门窗特性、有效字高已独立重开")
        if correct and result["counts"].get("opening-width"):
            font = directory / "opening-font"
            capture_step(current, font, font=True)
            current = font / "repaired.dwg"
            repaired_notes.append(f"门窗字宽规范化 {result['counts']['opening-width']} 项")
            capture = directory / "after-font"
            capture_step(current, capture)
            result = assess(capture, basis, source)
            write_new(directory / "checks-after-font.json", result)
        if correct and result["repairs"]:
            plan = directory / "repairs.tsv"
            plan.write_text("\n".join("\t".join(map(str, r)) for r in result["repairs"]) + "\n", "utf-8-sig")
            repair = directory / "repair"
            capture_step(current, repair, repairs=plan)
            repaired_notes.append(f"局部几何/图层纠偏 {len(result['repairs'])} 项")
            current = repair / "repaired.dwg"
            capture = directory / "read-1"
            capture_step(current, capture)
            result = assess(capture, basis, source)
            write_new(directory / "checks-1.json", result)
        model_rows = [json.loads(line) for line in (capture / "model.jsonl").read_text("utf-8-sig").splitlines() if line.strip()]
        paper_data = read(capture / "paper.json") if (capture / "paper.json").is_file() else None
        ac = None
        ac_evidence = {}
        if final or 'indoorAC' in basis:
            from indoor_ac import check as check_indoor_ac, project_from_basis, reopened_model
            model = reopened_model(capture/'model.jsonl',current)
            ac = check_indoor_ac(model, project_from_basis(basis))
            ac['drawingSHA256'] = digest(current)
            ac_check_path = directory/'indoor-ac-check.json'
            write_new(ac_check_path, ac)
            ac_evidence['check'] = dict(name=ac_check_path.name, path=str(ac_check_path), sha256=digest(ac_check_path))
            if ac['rooms'] or ac['issues']:
                result['scope']['indoorAC'] = sum(len(room['rooms']) for room in ac['rooms'])
            if ac['issues']:
                result['issues'].extend(
                    dict(check='indoor-ac', object='indoorAC', view=None, detail=msg)
                    for msg in ac['issues']
                )
                result['counts']['indoor-ac'] = len(ac['issues'])
        if final and not frozen_route:
            from p0_review import report
            def capture_source_walls():
                original_read = directory / 'p0-original'
                capture_step(source, original_read)
                return original_read / 'model.jsonl'
            p0 = report(source, current, survey, capture / 'model.jsonl', evidence, evidence_path,
                        source_capture=capture_source_walls,
                        expected_evidence_sha=(basis.get('p0Evidence') or {}).get('sha256'))
            write_new(directory / 'p0-independent.json', p0)
            for issue in p0['issues']:
                result['issues'].append(issue)
                key = issue['check']
                result['counts'][key] = result['counts'].get(key, 0) + 1
        depth_evidence = {}
        depth_check = None
        depth_basis = basis.get('constructionDepth')
        legacy_depth_exempt = frozen_route or (not depth_basis and final and (
            basis.get('allowLegacyNoConstructionDepth') is True or _is_legacy_route(workspace, basis.get('sourceSHA256'))))
        paper_required = final and not legacy_depth_exempt
        paper_status = '未执行'
        if depth_basis and p0:
            from p1_room_writer import normalize_depth
            topology = p0['bathroomTopology']
            try:
                depth_basis = normalize_depth(depth_basis, topology, evidence.get('bathroomExhaust', []))
            except ValueError as error:
                result['issues'].append(dict(check='bathroom-design-basis', object='卫生间', detail=str(error)))
                result['counts']['bathroom-design-basis'] = 1
        if depth_basis:
            from plan_construction_depth import check_model as check_depth_model
            depth_check = check_depth_model(model_rows, paper_data, depth_basis, strict=bool(final))
            depth_check['drawingSHA256'] = digest(current)
            depth_check_path = directory / 'construction-depth-check.json'
            write_new(depth_check_path, depth_check)
            depth_evidence['check'] = dict(name=depth_check_path.name, path=str(depth_check_path), sha256=digest(depth_check_path))
            if depth_check['issues']:
                result['issues'].extend(
                    dict(check=item['check'], object=item['object'], view=None, detail=item['detail'])
                    for item in depth_check['issues']
                )
                for k, cnt in depth_check['counts'].items():
                    result['counts'][k] = result['counts'].get(k, 0) + cnt
        elif final:
            if not legacy_depth_exempt:
                result['issues'].append(dict(
                    check='construction-depth-missing',
                    object='constructionDepth',
                    view=None,
                    detail='终版复核缺少 review-basis.json 的 constructionDepth 施工图深度核验清单（仅历史登记分流项目或显式 allowLegacyNoConstructionDepth 可豁免）',
                ))
                result['counts']['construction-depth-missing'] = 1
            from plan_construction_depth import check_rainwater_sequence, extract_rainwater_pipes
            pipe_issues = check_rainwater_sequence(extract_rainwater_pipes(model_rows))
            if pipe_issues:
                result['issues'].extend(
                    dict(check=item['check'], object=item['object'], view=None, detail=item['detail'])
                    for item in pipe_issues
                )
                result['counts']['rainwater-pipe-gap'] = len(pipe_issues)
        ok = not result["issues"] and bool(sum(result["scope"].values()))
        deliver = []
        registered_systems = (basis.get('indoorAC') or {}).get('systems', [])
        if (final or ac_plot_check) and len((ac or {}).get('rooms', [])) != len(registered_systems):
            result['issues'].append(dict(check='indoor-ac-coverage', object='indoorAC', detail='冻结的应核机组与重开配对机组数量不符'))
            result['counts']['indoor-ac-coverage'] = 1
            ok = False
        if final or ac_plot_check:
            if not basis.get("layouts"):
                raise ValueError("缺少由原图冻结的图幅和布局清单")
            layouts = basis["layouts"]
            actual = read(capture / "layouts.json")
            if len(layouts) != len(set(layouts)) or set(actual) != set(layouts):
                raise ValueError("最终有效布局与源图幅不一致 " + str(actual))
        if ok and layouts:
            capture_step(current, directory / "plots", layouts=layouts)
            if (final or ac_plot_check) and ac and ac['rooms']:
                from indoor_ac import check_print
                from plan_print_review import validate_ac_print
                try:
                    paper = check_print(directory/'plots',current,ac)
                    ac_print_path = directory/'indoor-ac-print.json'
                    write_new(ac_print_path, paper)
                    ac_evidence['print'] = dict(name=ac_print_path.name, path=str(ac_print_path), sha256=digest(ac_print_path))
                    validate_ac_print(read(ac_print_path), ac['rooms'], layouts, directory/'plots', current)
                except (ValueError, KeyError, OSError, TypeError) as exc:
                    result['issues'].append(dict(check='indoor-ac-print', object='indoorAC', view=None, detail=str(exc)))
                    result['counts']['indoor-ac-print'] = 1
                    ok = False
            if ok and depth_basis and depth_basis.get('paperCollisionCheck', True):
                from indoor_ac import reopened_model
                from plan_construction_depth import check_print_collisions
                from plan_print_review import read_depth_print
                paper_status = '未通过'
                try:
                    plot_rows = reopened_model(directory / 'plots/model.jsonl', current)
                    depth_print = check_print_collisions(directory / 'plots', current, plot_rows, depth_basis)
                    depth_print_path = directory / 'construction-depth-print.json'
                    write_new(depth_print_path, depth_print)
                    depth_evidence['print'] = dict(name=depth_print_path.name, path=str(depth_print_path), sha256=digest(depth_print_path))
                    proof = read_depth_print(depth_evidence['print'], current, layouts)
                    if proof['verified']:
                        paper_status = '已通过'
                    else:
                        for col in proof['collisions']:
                            result['issues'].append(dict(check='construction-depth-print', object=','.join(col['objects']), view=col['layout'], detail=col['detail']))
                        result['counts']['construction-depth-print'] = len(proof['collisions'])
                except (ValueError, KeyError, OSError, TypeError) as exc:
                    result['issues'].append(dict(check='construction-depth-print', object='纸面防撞', detail=str(exc)))
                    result['counts']['construction-depth-print'] = 1
                ok = paper_status == '已通过'
        if paper_required and paper_status == '未执行':
            result['issues'].append(dict(check='construction-depth-print', object='纸面防撞', detail='纸面防撞未执行'))
            result['counts']['construction-depth-print'] = 1
            ok = False
        if ok and layouts and (final or ac_plot_check):
            printed = finish_documents(directory, current, initial, list(layouts), basis)
            deliver.append(dict(name=printed.name, path=str(printed), sha256=digest(printed)))
    if ok and final:
        if not basis.get("wallHeights"):
            raise ValueError("缺少源楼层及逐墙目标高度")
        reused_walls = reusable_wall_readback(current, basis, directory, initial)
        if reused_walls is not None:
            walls_dir = directory / "walls"
            walls_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(reused_walls, walls_dir / "storey-wall-height-readback.json")
            check = read(walls_dir / "storey-wall-height-readback.json")
        else:
            from wall_height_pipeline import reconcile_wall_heights_from_model
            check = reconcile_wall_heights_from_model(
                capture, current, basis["wallHeights"], directory / "walls", source_sha=basis["sourceSHA256"]
            )
        if not check["verified"] or check["outputSHA256"] != digest(current):
            raise ValueError("同版逐墙复核未闭合")
        checklist = directory / (initial.stem + "_同版核对单.txt")
        lines = [
            "最终 DWG SHA256　" + digest(current),
            *(["初版生成 DWG SHA256　" + digest(initial), "本次复核闭环修复　" + "；".join(repaired_notes)] if current != initial else []),
            "同版实打图幅　" + "、".join(layouts),
            "原生读回　" + "，".join(k + " " + str(v) for k, v in result["scope"].items()),
            "逐墙读回　" + str(len(check["walls"])) + " 段" + ("（复用同版已重开墙高凭据）" if reused_walls is not None else ""),
            "复核用时　" + str(round(time.time() - started, 1)) + " 秒",
        ]
        bathrooms = (p0 or {}).get('bathroomTopology', {})
        if bathrooms.get('verified'):
            by_floor = {}
            for room in bathrooms['rooms']:
                floor = str(room.get('floor') or '未标层')
                totals = by_floor.setdefault(floor, [0,0,0])
                totals[0] += 1
                totals[1] += len(room['observedNames'])
                totals[2] += len(room['observedPD1'])
            for floor, (count, names, holes) in by_floor.items():
                lines.append(f'卫生间独立重开　楼层 {floor}　{count} 间，实读房名 {names} 处，PD1 {holes} 组。')
        lines += basis.get("notes", [])
        lines.append("P0 复核范围　原图外墙门窗、厨卫留洞、完成面标高来源、偏墙定位轴及关联测站。"
                     if p0 else "历史登记路线复现　P0 独立检查覆盖未验证。")
        prefix = "继承初版待核（返修后未重算关闭）　" if current != initial else "继承待核　"
        for pending in initial.parent.glob(initial.stem + "*遗留清单.csv"):
            with pending.open(encoding="utf-8-sig", newline="") as entries:
                rows = list(csv.DictReader(entries))
            for row in rows:
                if row.get("DWG SHA-256") != digest(initial):
                    raise ValueError("前序遗留项与生成图不符")
                lines.append(prefix + " / ".join(row.get(k, "") for k in ("对象", "类别", "原因")))
        paper_evidence = directory / "plotted-caption-heights.json"
        if paper_evidence.exists():
            items = read(paper_evidence)["captions"]
            cap_h = float(basis.get("openingTextHeightMM", 2.5))
            lines.append(f"门窗编号 {len(items)} 樘：天正特性文字高度 {cap_h:g}，逐樘同版 PDF 量测纸面字高 {cap_h:g} mm（容差 ±0.085 mm）。")
        if basis.get("dimensions"):
            lines.append("已逐段重开核对尺寸文字样式 _TCH_DIM 的宽度因子 0.7。")
        if 'print' in ac_evidence and ac and ac.get("rooms"):
            room_total = sum(len(r["rooms"]) for r in ac["rooms"])
            block_total = len({r["block"] for r in ac["rooms"]})
            lines.append(
                f"室内空调 {room_total} 间（{len(ac['rooms'])} 台系统，外机块 {block_total} 个）："
                "独立重开核对单墙零折点直穿、出风朝向、KD1/KD2 及块内三件构成，同版 PDF 逐间核对实打图形、框内 AC 及防重叠。"
            )
        outdoor = (ac or {}).get('outdoorPlacement')
        if outdoor and outdoor['frames']:
            nearest = min(outdoor['pairs'], key=lambda pair: pair['clearanceMM'], default=None)
            lines.append(f"室外机实测 {len(outdoor['frames'])} 个机框，同层核对 {len(outdoor['pairs'])} 对，"
                         f"净距下限 {outdoor['minimumMM']:g} mm。")
            if nearest:
                lines.append(f"最小净距 {nearest['clearanceMM']:.3f} mm，楼层 {nearest['floor']}，"
                             f"机身 {' / '.join(nearest['blocks'])}。")
            for note in outdoor['warnings'] + outdoor.get('selection',{}).get('warnings',[]):
                lines.append('室外机待核　' + str(note))
        if depth_check and depth_check.get("verified"):
            pipes_str = "、".join(depth_check.get("rainwaterPipesFound") or ()) or "无"
            lines.append(
                f"施工图深度核验通过（模型）：模板底栏与图签独立分块、图名与图签同名、厨卫留洞 PD1~PD3、楼梯上下行与室外砖砌踏步及雨水立管（{pipes_str}）。"
            )
        lines.append('纸面防撞' + paper_status)
        if depth_check and depth_check.get("pendingItems"):
            pending_csv = directory / "construction-depth-pending.csv"
            cur_sha = digest(current)
            with pending_csv.open("w", encoding="utf-8-sig", newline="") as f_csv:
                writer = csv.writer(f_csv)
                writer.writerow(["DWG SHA-256", "对象", "类别", "原因"])
                for p_item in depth_check["pendingItems"]:
                    obj_str = " ".join(
                        part for part in (
                            f"第{p_item['floor']}层" if p_item.get("floor") is not None else "",
                            str(p_item.get("room") or ""),
                        ) if part
                    ) or str(p_item.get("code") or "待核项")
                    code_str = str(p_item.get("code") or "待核")
                    reason_str = str(p_item.get("reason") or "待专业核定")
                    writer.writerow([cur_sha, obj_str, code_str, reason_str])
                    lines.append(f"施工图深度待核　{obj_str} / {code_str} / {reason_str}")
            depth_evidence["pendingCSV"] = dict(name=pending_csv.name, path=str(pending_csv), sha256=digest(pending_csv))
        checklist.write_text("\n".join(lines) + "\n", "utf-8-sig")
        deliver.append(dict(name=checklist.name, path=str(checklist), sha256=digest(checklist)))
    if final and not ok:
        diagnostics = ['终核未通过', '纸面防撞' + paper_status]
        diagnostics.extend(f"{item['check']}　{item['detail']}" for item in result['issues'])
        (directory / '终核未通过.txt').write_text('\n'.join(diagnostics) + '\n', 'utf-8-sig')
    write_new(
        directory / "review.json",
        dict(
            verified=ok,
            **({'auditScope': 'read-only-ac-plot'} if ac_plot_check else {}),
            issues=result['issues'],
            paperCollision=dict(required=paper_required, status=paper_status),
            basisSHA256=digest(binding),
            sourceSHA256=digest(source),
            inputDrawing=str(initial),
            drawing=str(current),
            drawingSHA256=digest(current),
            deliveryFiles=deliver,
            counts=result["counts"],
            independentP0=('passed' if p0 and p0['verified'] else 'issues' if p0
                           else 'historical-replay' if frozen_route else 'not-final'),
            scope=result["scope"],
            layouts=list(layouts) if ok else [],
            **({"indoorACEvidence": ac_evidence} if ac_evidence else {}),
            **({"constructionDepthEvidence": depth_evidence} if depth_evidence else {}),
        ),
    )
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("source", "drawing", "basis", "work", "workspace"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--layout", action="append", default=[])
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--ac-plot-check", action="store_true")
    parser.add_argument("--basis-directory", type=Path)
    a = parser.parse_args()
    raise SystemExit(0 if review(a.source, a.drawing, a.basis, a.work, a.workspace, a.repair, a.layout,
                                 a.final, a.basis_directory, ac_plot_check=a.ac_plot_check) else 2)
