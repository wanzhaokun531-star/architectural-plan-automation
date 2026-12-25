"""Verify construction-plan depth rules: template bottom strip, titles/areas, PD1~PD3, stairs/steps, drainage, and paper collisions."""
from collections import Counter, defaultdict
import math
from pathlib import Path
import re

from plan_runtime_identity import digest, read

CONTRACT = 'plan.construction-depth.v1'
CROSS_FLOOR_TOLERANCE_MM = 20.0
DEFAULT_RAINWATER_RADIUS_MM = 55.0
TEMPLATE_DWG = '平面标注.dwg'
AC_LAYER = 'J-空调机位'
AC_LAYER_ACI = 120
KB_LAYER = 'J-PM-厨卫'
KB_LAYER_ACI = 33
WATER_HEATER_LAYER = 'A-电气专业设备'
WATER_HEATER_LAYER_ACI = 33
SECTION2_WATER_HEATER_BOX_DONOR = '1AD6'
SECTION2_WATER_HEATER_TEXT_DONOR = '1AD5'
BOTTOM_STRIP_BLOCKS = ('fg54455445', 'gf454543', 'A$C908d61bb')
BOTTOM_STRIP_DONORS = {'horizontal': '1648', 'vertical': '17E3'}
SECTION2_HOLE_BLOCK_DONORS = {
    'KD1': '1AB8', 'KD2': '1AB8', 'KD3': '1AB8',
    'PD1': '1ABA', 'PD2': '1ABA', 'PD3': '1ABA',
}
SECTION2_CALLOUT_DONORS = {
    'KD1': '1AB9', 'KD2': '1AD3', 'KD3': '1AD8',
    'PD1': '1ABC', 'PD2': '1ABD', 'PD3': '1ACC',
}
SECTION2_AC_UNIT_DONORS = {
    'cabinet': '1AEC',
    'wallMount': '1AB0',
    'outdoorLowSingle': '1AB1',
    'outdoorSingle': '1AB2',
    'outdoorDouble': '1AB7',
}
SECTION2_RAINWATER_CALLOUT_DONOR = '1ABC'
BOTTOM_STRIP_DEFAULT_BOXES = {
    'horizontal': [18.0, 7.6, 523.5],
    'vertical': [18.0, 7.6, 80.0, 412.0],
}
SECTION2_AC_BLOCKS = (
    '空调柜机', '空调挂机', '低位空调机', '高位空调机', 'FGGG',
    'LH-A-留洞-常规模型-空调孔 - KT2-778785-A-CT-F03-三层平面图_XX_',
)
SECTION2_KB_BLOCKS = ('A$C17957AA0',)

_PIPE_RE = re.compile(r'^Y([1-9][0-9]*)$')












from plan_depth_strip_and_titleblock import (
    BOTTOM_STRIP_FIXED_CLAUSES,
    _TB_TOKENS,
    _WIDE_PLAIN_DOOR_RE,
    _canonical_tb_label,
    _collect_bottom_strips,
    _collect_model_titleblocks,
    _is_bottom_strip,
    _norm_box2d,
    _norm_clause,
    _strip_table_geometry,
    _strip_text_leaves,
    check_bottom_strip_cell_overflow,
    check_bottom_strip_fixed_text,
    check_bottom_strip_placement,
    extract_titleblock_fields,
    validate_bottom_strip_replacements,
)

from plan_depth_titles import (  # noqa: E402
    _CN_NUM,
    _SLOPE_RATIO_RE,
    _SLOPE_PCT_RE,
    _HOLE_RE,
    _AREA_UNIT_RE,
    _NON_SLOPE_LAYERS,
    _is_slope_text,
    _norm,
    _area_text,
    _area_measurement,
    check_view_content,
    _read_block_titles,
    _valid_bounds,
    _center,
    _point_in_bounds,
    _boxes_intersect,
    _cn_int,
    _union_bounds,
    _iter_model_texts,
    _nonblank_str,
    _is_roof_title,
    _sheets_or_paper_has_roof,
    _has_free_draining_roof_zone,
    _has_roof_drainage_zone,
    _balcony_terrace_missing_zones,
    _unmatched_slope_zones,
    _native_title_underline,
)
from plan_depth_rainwater import (  # noqa: E402
    _pipe_annotation,
    extract_rainwater_pipes,
    _resolve_floor_origin,
    _floor_sort_key,
    _norm_floor_token,
    _transition_authorized,
    check_rainwater_sequence,
    _physical_pipes,
    _read_line_segment,
    _step_measurements,
    audit_outdoor_steps_and_columns,
)
from plan_depth_writer import _DEFAULT_HOLE_DIAM, build_plan_fragment  # noqa: E402


def check_model(model_rows, paper_data, depth_spec, *, strict=False, source_rows=None, heater_evidence=None):
    """Run all 5 construction-depth model & paper-space rule gates."""
    issues = []
    pending_items = []
    spec = depth_spec or {}

    def add_issue(kind, obj, reason):
        issues.append({'check': kind, 'object': str(obj), 'detail': reason})

    all_texts = list(_iter_model_texts(model_rows))

    # 0. Strict anti-bypass completeness check (final=True)
    bs_check = spec.get('bottomStrip') or {}
    ta_check = spec.get('titleAndArea') or {}
    if strict:
        if bs_check.get('required', True):
            if not str(bs_check.get('doorJambText') or '').strip() or not str(bs_check.get('exteriorWallThicknessText') or '').strip():
                add_issue('depth-spec-incomplete', '底栏说明', '终版核验要求 bottomStrip 填写门垛（doorJambText）与外墙厚（exteriorWallThicknessText）说明')
        sheets_cfg = ta_check.get('sheets') or []
        if not sheets_cfg:
            add_issue('depth-spec-incomplete', '图名与面积', '终版核验缺少 titleAndArea.sheets 图名与面积核验清单')
        elif isinstance(paper_data, dict) and paper_data:
            covered = {s.get('layout') for s in sheets_cfg if s.get('layout')}
            for layout_name in paper_data:
                if layout_name not in covered:
                    add_issue('depth-spec-incomplete', layout_name, f'布局 {layout_name} 未纳入 titleAndArea.sheets 核验清单')
        from ac_room_coverage import classify_wet_or_drainage_room
        from p0_openings import _floor as _row_floor
        visible_texts = list(_iter_model_texts(model_rows, visible_only=True))
        has_kb_room = False
        balcony_terrace_rooms = []
        has_stair_room = False
        has_model_steps = False
        has_roof_drain = _sheets_or_paper_has_roof(sheets_cfg, paper_data)
        has_gutter = False
        _roof_layers = ('A-房间名称', 'PUB_TEXT', 'PUB_TITLE', 'A-屋面', 'A-排水', 'A-雨水立管', 'TEXT', '0')
        seen_balc_handles = set()
        reference=set(spec.get('referenceHandles',[])) if 'drainageInventory' in spec else set()
        for row, val, _, ctr in visible_texts:
            if row.get('handle') in reference:
                continue
            lyr = str(row.get('layer') or '')
            is_void = any(tok in val for tok in ('上空', '挑空'))
            if not is_void and (any(tok in val for tok in ('砖砌踏步', '台阶')) or any(tok in lyr for tok in ('踏步', '台阶'))):
                has_model_steps = True
            if not is_void and lyr in _roof_layers and any(tok in val for tok in ('屋面', '屋顶', '天沟')):
                has_roof_drain = True
                if '天沟' in val:
                    has_gutter = True
            is_room_lyr = lyr == 'A-房间名称' or '房间' in lyr
            if not is_room_lyr and lyr not in ('PUB_TEXT', 'TEXT'):
                continue
            cls = classify_wet_or_drainage_room(val)
            if cls in ('balcony', 'terrace'):
                rh = row.get('handle') or (val, ctr)
                if rh not in seen_balc_handles:
                    seen_balc_handles.add(rh)
                    balcony_terrace_rooms.append((val, ctr, _row_floor(row)))
            if not is_room_lyr:
                continue
            if not is_void and any(tok in val for tok in ('门厅', '街檐')):
                has_model_steps = True
            if '楼梯' in val:
                has_stair_room = True
            if cls in ('bath', 'kitchen'):
                has_kb_room = True
        no_drain_basis = _nonblank_str(spec.get('noDrainageBasis'))
        no_stairs_basis = _nonblank_str(spec.get('noStairsBasis'))
        no_steps_basis = _nonblank_str(spec.get('noOutdoorStepsBasis'))
        no_pipes_basis = _nonblank_str(spec.get('noRainwaterPipesBasis'))
        vis_src_rows = [r for r in (source_rows or ()) if r.get('visibleForPlot') is not False and r.get('handle') not in reference]
        src_texts = list(_iter_model_texts(vis_src_rows, visible_only=True)) if vis_src_rows else []
        src_has_roof = False
        for r, val, _, ctr in src_texts:
            lyr = str(r.get('layer') or '')
            is_void = any(tok in val for tok in ('上空', '挑空'))
            if not is_void and lyr in _roof_layers and any(tok in val for tok in ('屋面', '屋顶', '天沟')):
                src_has_roof = True
                if '天沟' in val:
                    has_gutter = True
            if (lyr in _roof_layers or '房间' in lyr) and classify_wet_or_drainage_room(val) in ('balcony', 'terrace'):
                sh = r.get('handle')
                fl = _row_floor(r)
                already = (sh and sh in seen_balc_handles) or any(
                    ex_ctr is not None and ctr is not None
                    and (fl is None or ex_fl is None or str(fl) == str(ex_fl))
                    and math.hypot(ex_ctr[0] - ctr[0], ex_ctr[1] - ctr[1]) <= 1500.0
                    for _, ex_ctr, ex_fl in balcony_terrace_rooms
                )
                if not already:
                    if sh:
                        seen_balc_handles.add(sh)
                    balcony_terrace_rooms.append((val, ctr, fl))
        has_balcony_terrace = bool(balcony_terrace_rooms)
        has_any_roof = has_roof_drain or src_has_roof
        native_stairs = [row for row in (model_rows or ()) if row.get('type') in ('TDbRectStair', 'TDbMultiStair', 'TDbArcStair') and row.get('visibleForPlot') is not False]
        has_stair_obj = bool(native_stairs)
        if has_kb_room and not spec.get('kitchenBathHoles'):
            add_issue('depth-spec-incomplete', '厨卫留洞', '模型存在卫生间/厨房房间，但 constructionDepth.kitchenBathHoles 为空')
        missing_balc = _balcony_terrace_missing_zones(balcony_terrace_rooms, spec.get('drainageZones') or ())
        if missing_balc:
            add_issue('depth-spec-incomplete', '排水坡向', f'模型或源图存在实际阳台/露台（{", ".join(missing_balc[:6])}）缺少非豁免的阳台/露台坡向区（屋面 freeDrainage 或 noDrainageBasis 不可豁免阳台/露台坡向）')
        has_collected_gutter = any(
            isinstance(z, dict) and not z.get('freeDrainage') and _nonblank_str(z.get('slope'))
            and ('天沟' in str(z.get('name') or '') or '屋面' in str(z.get('name') or ''))
            for z in (spec.get('drainageZones') or ())
        )
        if has_gutter and not has_collected_gutter and not no_drain_basis:
            add_issue('depth-spec-incomplete', '屋面排水坡向', '模型或源图存在天沟，但 constructionDepth.drainageZones 缺少非自由排水的天沟/屋面坡向区')
        elif has_any_roof and not _has_roof_drainage_zone(spec.get('drainageZones') or ()) and not no_drain_basis:
            add_issue('depth-spec-incomplete', '屋面排水坡向', '模型、图幅或源图存在屋面/屋顶/天沟，但 constructionDepth.drainageZones 缺少屋面坡向区/自由排水声明且缺少非空文本 noDrainageBasis')
        if (has_stair_obj or has_stair_room) and not spec.get('stairs'):
            add_issue('depth-spec-incomplete', '楼梯上下行', '模型存在楼梯对象或楼梯间，但 constructionDepth.stairs 为空')
        if (spec.get('stairs') or has_stair_obj or has_stair_room) and type(spec.get('topFloorStairToRoof')) is not bool:
            add_issue('depth-spec-incomplete', '顶层楼梯去向', '终版核验须明确 topFloorStairToRoof（顶层楼梯是否继续上屋面 true/false），禁止留空')
        if has_stair_room and not spec.get('stairs') and not has_stair_obj and not spec.get('allowLineworkStair'):
            add_issue('stair-not-tianzheng-native', '楼梯', '检测到楼梯间，但模型无原生可编辑天正楼梯对象 TDbRectStair/TDbMultiStair/TDbArcStair，禁止沿用普通踏步线')
        if vis_src_rows:
            src_has_stairs = any(
                r.get('type') in ('TDbRectStair', 'TDbMultiStair', 'TDbArcStair', 'TDbSpiralStair')
                for r in vis_src_rows
            ) or any(
                ('楼梯' in val and r.get('layer') in ('A-房间名称', 'PUB_TEXT', 'A-楼梯', 'STAIR'))
                for r, val, _, _ in src_texts
            )
            if src_has_stairs and not spec.get('stairs') and not no_stairs_basis and not spec.get('allowLineworkStair'):
                add_issue('stair-missing', '楼梯', '源图存在楼梯或楼梯间，但 constructionDepth.stairs 与模型均未登记/未落位（须核定或填 noStairsBasis）')
        src_has_steps = any(
            not any(v in val for v in ('上空', '挑空'))
            and (any(tok in val for tok in ('砖砌踏步', '台阶', '门厅', '街檐'))
                 or any(tok in str(r.get('layer') or '') for tok in ('踏步', '台阶')))
            for r, val, _, _ in src_texts
        )
        if (has_model_steps or src_has_steps) and not spec.get('outdoorSteps') and not no_steps_basis:
            add_issue('outdoor-step-missing', '室外台阶', '模型或源图存在门厅/街檐/室外台阶线索，但 constructionDepth.outdoorSteps 为空且缺少 noOutdoorStepsBasis')
        src_pipes = extract_rainwater_pipes(vis_src_rows) if vis_src_rows else []
        free_roof_only = _has_free_draining_roof_zone(spec.get('drainageZones') or ()) and not (has_balcony_terrace or has_gutter or src_pipes)
        if (has_balcony_terrace or has_gutter or bool(src_pipes) or (has_any_roof and not free_roof_only)) and not spec.get('rainwaterPipes') and not no_pipes_basis:
            add_issue('rainwater-pipe-missing', '雨水立管', '模型、图幅或源图存在屋面/天沟/露台/阳台或雨水立管，但 constructionDepth.rainwaterPipes 为空且缺少 noRainwaterPipesBasis')
    else:
        native_stairs = [row for row in (model_rows or ()) if row.get('type') in ('TDbRectStair', 'TDbMultiStair', 'TDbArcStair')]
        if spec.get('requireNativeStair'):
            has_stair_room = any(row.get('layer') == 'A-房间名称' and '楼梯' in val for row, val, _, _ in all_texts)
            if has_stair_room and not spec.get('stairs') and not native_stairs and not spec.get('allowLineworkStair'):
                add_issue('stair-not-tianzheng-native', '楼梯', '检测到楼梯间，但模型无原生可编辑天正楼梯对象 TDbRectStair/TDbMultiStair/TDbArcStair，禁止沿用普通踏步线')

    # 1. Bottom strip (legend, elevation table, notes) visibility, separation from titleblock, & content
    bs = spec.get('bottomStrip') or {}
    if bs.get('required', True):
        req_secs = bs.get('requiredSections') or ['平面图例', '房间楼面标高表', '图纸说明']
        model_strips, paper_strips = _collect_bottom_strips(model_rows, paper_data, req_secs)
        single_source = bool(bs.get('singleSourceOnly', False))
        if single_source and model_strips and paper_strips:
            add_issue('bottom-strip-dual-source', '底栏', '模板底栏在模型空间与布局空间双源重复放置，须改单源放置（优先仅放布局空间）')
        elif not model_strips and not paper_strips:
            add_issue('bottom-strip-missing', '底栏', '未检出含平面图例/房间楼面标高表/图纸说明的模板底栏')
        else:
            active_strips = paper_strips or model_strips
            if strict and (not single_source or paper_strips or bs.get('preferredSpace') == 'paper'):
                for sheet in ta_check.get('sheets') or ():
                    layout = sheet.get('layout')
                    strips = [st for st in paper_strips if st['layout'] == layout]
                    if len(strips) != 1:
                        add_issue('bottom-strip-layout', layout, f'本布局应有一个独立底栏，实际读回 {len(strips)} 个')
                    elif not all(_norm(section) in _norm(''.join(strips[0]['texts'])) for section in req_secs):
                        add_issue('bottom-strip-section', layout, '本布局的实际底栏缺必要栏目')
            if bs.get('requireModelVisibility'):
                model_titleblocks = _collect_model_titleblocks(model_rows, req_secs)
                if not model_strips:
                    add_issue('bottom-strip-model-missing', '底栏', '模型空间未检出独立底栏块，打开 DWG 模型空间看不到图例/标高表/说明')
                if (bs.get('requireModelTitleblock', False) or (strict and bs.get('requireModelTitleblock', True))) and not model_titleblocks:
                    add_issue('titleblock-model-missing', '图框图签', '模型空间未检出独立图框/图签块，打开 DWG 模型空间看不到图幅与图签')
                if (strict or bs.get('requirePerSheetModelVisibility')) and not bs.get('allowSharedModelStrip'):
                    expected_sheets = len((spec.get('titleAndArea') or {}).get('sheets') or ())
                    if expected_sheets > 0 and len(model_strips) < expected_sheets:
                        add_issue('bottom-strip-model-count', '底栏', f'模型空间独立底栏块数量（{len(model_strips)}）少于图幅数（{expected_sheets}），部分楼层打开模型看不到底栏')
                    if expected_sheets > 0 and bs.get('requireModelTitleblock', strict) and len(model_titleblocks) < expected_sheets:
                        add_issue('titleblock-model-count', '图框图签', f'模型空间独立图框/图签块数量（{len(model_titleblocks)}）少于图幅数（{expected_sheets}），部分楼层打开模型看不到图框图签')
            if single_source and bs.get('preferredSpace') == 'paper' and paper_data is not None and not paper_strips:
                add_issue('bottom-strip-space', '底栏', '底栏未放置于布局纸空间')
            if bs.get('requireSeparateFromTitleblock', True):
                for st in model_strips + paper_strips:
                    st_blob = ' '.join(_norm(t) for t in st['texts'])
                    tb_hits = sum(1 for tok in _TB_TOKENS if tok in st_blob)
                    if tb_hits >= 2:
                        add_issue('bottom-strip-merged-with-titleblock', st.get('handle') or '底栏', '底栏说明图例与图框图签合并为同一总块，须拆分为各自独立可选块')
            if strict and not bs.get('allowPendingPlaceholders'):
                for st in active_strips:
                    hits = [t for t in st['texts'] if any(tok in str(t) for tok in ('待定', 'TBD', '???'))]
                    if hits:
                        loc = st.get('layout') or st.get('handle') or '底栏'
                        add_issue('bottom-strip-pending-placeholder', loc,
                                  f'底栏({loc})仍残留“待定”占位文本（{len(hits)}处），须改为实际确认值或经审批后在遗留清单说明')
            combined_text = ' '.join(_norm(t) for st in active_strips for t in st['texts'])
            for sec in req_secs:
                if _norm(sec) not in combined_text:
                    add_issue('bottom-strip-section', sec, f'底栏缺少必要栏目：{sec}')
            grid_layer = bs.get('gridLayer')
            if grid_layer:
                reported_layers = [l for st in active_strips for l in st['childLayers']]
                if reported_layers and grid_layer not in reported_layers:
                    add_issue('bottom-strip-grid-layer', grid_layer, f'底栏表格线未使用规定图层 {grid_layer}')
            for key_label, val in (('门垛说明', bs.get('doorJambText')), ('外墙厚说明', bs.get('exteriorWallThicknessText'))):
                if val and _norm(val) not in combined_text:
                    add_issue('bottom-strip-notes', key_label, f'图纸说明缺少本项目 {key_label} 数值：{val}')
            # P0-4 Dual Gates: Gate A (fixed template text anti-tamper) + Gate B (cell border overflow)
            if not bs.get('allowFixedTextModification'):
                for st in active_strips:
                    issues.extend(check_bottom_strip_fixed_text(st, bs))
            for st in active_strips:
                issues.extend(check_bottom_strip_cell_overflow(st))
            for st in paper_strips:
                st_lay = st.get('layout') or ''
                st_bounds = st.get('bounds')
                if not st_bounds:
                    st_geom = _strip_table_geometry(st)
                    if st_geom is not None:
                        st_bounds = [[st_geom['xMin'], st_geom['yMin']], [st_geom['xMax'], st_geom['yMax']]]
                vp_box = (bs.get('viewports') or spec.get('viewports') or {}).get(st_lay)
                tb_box = None
                if isinstance(paper_data, dict) and st_lay in paper_data:
                    for blk in (paper_data[st_lay] or {}).get('blocks') or ():
                        bn = str(blk.get('blockName') or '').upper()
                        if 'TITLEBLOCK' in bn or '图框' in bn or '图签' in bn:
                            tb_box = blk.get('bounds')
                            if tb_box:
                                break
                issues.extend(
                    check_bottom_strip_placement(
                        st_bounds,
                        vp_box,
                        sheet_bounds=tb_box,
                        layout=st_lay,
                        block_name=st.get('blockName') or '',
                    )
                )
            used_codes = set(bs.get('requireLegendCodes') or ())
            for _, val, _, _ in all_texts:
                nv = _norm(val).upper()
                if _HOLE_RE.match(nv):
                    used_codes.add(nv)
                elif _PIPE_RE.match(nv):
                    used_codes.add('Y')
            for code in sorted(used_codes):
                if code == 'Y':
                    if not any(tok in combined_text for tok in ('雨水', '立管', '坡向')):
                        add_issue('bottom-strip-legend-coverage', '雨水/坡向', '图面含雨水立管/坡向标注，但底栏图例或说明中缺少雨水与坡向定义')
                elif _norm(code).upper() not in combined_text.upper():
                    add_issue('bottom-strip-legend-coverage', code, f'图面使用代号 {code}，但底栏图例中未检索到该条目')

    # 2. Title, S01 room-area ban, S06 sheet areas, and titleblock match
    for row in model_rows or ():
        if row.get('layer') == 'A-房间名称':
            for part in row.get('parts') or ():
                if _AREA_UNIT_RE.search(str(part.get('value') or '')):
                    add_issue('room-area-forbidden', row.get('handle', ''), f'房名标注内禁止出现面积：{part.get("value")}')
    ta = spec.get('titleAndArea') or {}
    project_identity = ta.get('projectIdentity') or spec.get('projectIdentity') or {}
    basis_dir_str = spec.get('_basisDirectory')
    basis_dir_path = Path(basis_dir_str) if basis_dir_str else None
    titleblock_fields_by_layout = {}

    def _verify_project_code_evidence(expected_code):
        """Verify that projectIdentity's adopted code is backed by an actual project confirmation record."""
        if not isinstance(project_identity, dict) or not expected_code:
            return False, '缺少 projectIdentity.projectCode 项目核定记录'
        rf = project_identity.get('recordFile')
        rsha = str(project_identity.get('recordSHA256') or '').strip().upper()
        if not rf:
            return False, 'projectIdentity 缺少 recordFile 项目确认依据文件'
        p = Path(str(rf))
        if not p.is_absolute() and basis_dir_path is not None:
            p = (basis_dir_path / p).resolve()
        if not p.is_file():
            return False, f'projectIdentity 引用的确认文件不存在: {rf}'
        if not rsha:
            return False, '图签核定记录缺少冻结 SHA-256'
        from plan_runtime_identity import digest as _file_digest
        if _file_digest(p) != rsha:
            return False, f'projectIdentity 引用的确认文件 SHA-256 不符: {rf}'
        txt = p.read_text(encoding='utf-8-sig', errors='replace')
        name = str(project_identity.get('projectName') or '').strip()
        if name and _norm(name) not in _norm(txt):
            return False, f'确认文件 {rf} 未绑定项目名称「{name}」'
        import re
        if not re.search(r'(?<![\w-])' + re.escape(expected_code) + r'(?![A-Za-z0-9_-])', txt, re.ASCII):
            return False, f'项目确认文件 {rf} 中未出现核定编号「{expected_code}」'
        return True, 'ok'

    for sheet in ta.get('sheets', ()):
        layout = sheet.get('layout', '')
        d_title = _norm(sheet.get('drawingTitle', ''))
        t_title = _norm(sheet.get('titleblockTitle', ''))
        if ta.get('requireTitleblockMatch', True) and d_title and t_title and d_title != t_title:
            add_issue('title-titleblock-mismatch', layout or d_title, f'图面图名「{sheet.get("drawingTitle")}」与图签图纸名称「{sheet.get("titleblockTitle")}」不一致')
        info = (paper_data or {}).get(layout) or {}
        paper_texts = info.get('texts', ())
        blocks = info.get('blocks', ())
        # Dual-track (AttributeReference + DBText/MText) titleblock field extraction
        sheet_tb_fields = {}
        for blk in blocks:
            extracted = extract_titleblock_fields(blk)
            for fk, fv in extracted.items():
                sheet_tb_fields.setdefault(fk, fv)
        if sheet_tb_fields:
            titleblock_fields_by_layout[layout] = {
                fk: {'value': fv['value'], 'source': fv['source']} for fk, fv in sheet_tb_fields.items()
            }
        visible_code_entry = sheet_tb_fields.get('项目编号')
        visible_proj_entry = sheet_tb_fields.get('工程名称')
        expected_code = str(sheet.get('projectCode') or project_identity.get('projectCode') or '').strip()
        expected_proj = str(sheet.get('projectName') or project_identity.get('projectName') or '').strip()
        if visible_code_entry is not None:
            vis_code = visible_code_entry['value'].strip()
            vis_src = visible_code_entry['source']
            if vis_code == '待核':
                pending_items.append({
                    'floor': None,
                    'room': f'{layout}图签',
                    'code': '项目编号待核',
                    'reason': f'布局 {layout} 图签（{vis_src}）标明项目编号为“待核”，须按书面授权带遗留交付或补录正式编号',
                })
            elif strict or expected_code or project_identity:
                if not expected_code:
                    add_issue(
                        'titleblock-project-code-unverified',
                        layout,
                        f'布局 {layout} 图签（{vis_src}）可见项目编号「{vis_code}」，但缺少本项目核定依据（疑似沿用模板/他项目旧号）',
                    )
                elif vis_code != expected_code:
                    add_issue(
                        'titleblock-project-code-mismatch',
                        layout,
                        f'布局 {layout} 图签（{vis_src}）实读项目编号「{vis_code}」与本项目核定编号「{expected_code}」不符',
                    )
                elif project_identity.get('recordFile') or strict:
                    ev_ok, ev_msg = _verify_project_code_evidence(expected_code)
                    if not ev_ok:
                        add_issue('titleblock-project-code-unverified', layout, f'布局 {layout} 项目编号「{vis_code}」依据未通过核验：{ev_msg}')
        elif strict or expected_code:
            add_issue('titleblock-project-code-missing', layout, f'布局 {layout} 图签未读出项目编号，须有核定编号或可见“待核”。')
        if visible_proj_entry is not None and expected_proj and _norm(visible_proj_entry['value']) != _norm(expected_proj):
            add_issue(
                'titleblock-project-name-mismatch',
                layout,
                f'布局 {layout} 图签（{visible_proj_entry["source"]}）工程名称「{visible_proj_entry["value"]}」与本项目「{expected_proj}」不符',
            )
        native_titles = [row for row in paper_texts if row.get('type') == 'TDbDrawingName']
        if strict and paper_data and layout in paper_data and not native_titles and not ta.get('allowPlainTitleText'):
            add_issue('title-not-tianzheng-native', layout, f'布局 {layout} 未使用天正原生带下划线图名对象（TDbDrawingName）')
        from native_title import uses_native_group,area_value
        if strict and d_title and uses_native_group(sheet):
            from native_title import audit_sheet
            audit_sheet(sheet, paper_texts, model_rows, add_issue)
            if sheet.get('insertTitleGroup'):
                from native_title import audit_frame
                audit_frame(sheet,info,model_rows,add_issue)
        for nt in native_titles:
            if strict and d_title and not uses_native_group(sheet):
                from native_title import title_ok
                if not title_ok(nt,sheet['drawingTitle'],sheet.get('drawingScale') or '1:100',1):
                    add_issue('title-standard-style',layout,'缺少国标图名或宋体比例的原生复核依据')
            if d_title in {_norm(v) for v in nt.get('texts', ())} and not _native_title_underline(nt, d_title):
                add_issue('title-underline-missing', f"{layout}:{nt.get('handle', 'TDbDrawingName')}",
                          f'布局 {layout} 原生图名 {nt.get("handle", "")} 未读出覆盖标题正文的可见水平下划线')
        title_rows = native_titles or [row for row in paper_texts
                                       if row.get('type') in ('AcDbText', 'AcDbMText', 'TDbText')]
        titles = {_norm(value) for row in title_rows for value in row.get('texts', ())}
        if d_title and d_title not in titles:
            add_issue('title-titleblock-mismatch', layout, f'布局 {layout} 未读回图面图名「{d_title}」')
        block_titles = {_norm(value) for block in blocks for value in _read_block_titles(block)}
        if t_title and t_title not in block_titles:
            add_issue('title-titleblock-mismatch', layout, f'布局 {layout} 图签块中未读回预期图纸名称「{t_title}」')
        areas = {_area_text(line) for row in (*paper_texts, *blocks) for value in row.get('texts', ())
                 for line in value.splitlines()}
        areas.update(area_value(r) for r in paper_texts if r.get('type')=='TDbText')
        areas.update(_area_text(value) for value in info.get('modelAreaTexts', ()))
        if sheet.get('isRoof'):
            roof_area = any(_area_measurement(area) for area in areas)
            if sheet.get('areaTexts') or roof_area:
                add_issue('roof-area-forbidden', layout, '屋顶平面不应列写建筑面积指标')
        else:
            for area_val in sheet.get('areaTexts', ()):
                if _area_text(area_val) not in areas:
                    add_issue('sheet-area-mismatch', layout or area_val, f'布局 {layout} 缺少预期建筑面积文本：{area_val}')

    # 3. Kitchen & bath holes (PD1~PD3) and AC KD1~KD3 native symbol & Section 2 layer check
    from p0_holes import _xy, PAIR_TOLERANCE_MM
    import plan_kitchen_leaders as kitchen
    hole_annots = []
    kd_annots = []
    for row, val, bounds, ctr in all_texts:
        nv = _norm(val).upper()
        if nv in ('PD1', 'PD2', 'PD3'):
            grips = row.get('grips') or []
            native_tip = _xy(grips[0]) if grips and row.get('type') in ('TDbSymbComposing', 'TDbSymbMultiLeader') else None
            hole_annots.append({'handle': row.get('handle', ''), 'type': row.get('type', ''), 'layer': row.get('layer', ''),
                                'code': nv, 'center': ctr, 'bounds': bounds, 'tip': native_tip,
                                'direction': kitchen.vector(grips) if native_tip else None})
        elif row.get('type') != 'AcDbBlockReference' and nv in ('KD1', 'KD2', 'KD3'):
            kd_annots.append({'handle': row.get('handle', ''), 'type': row.get('type', ''), 'layer': row.get('layer', ''), 'code': nv, 'center': ctr, 'bounds': bounds})
    matched_by_wall = defaultdict(list)
    req_native_sym = bool(spec.get('requireTemplateNativeSymbols'))
    req_sec2_layers = bool(spec.get('requireSection2Layers'))
    if req_native_sym and not spec.get('allowGenericAcSymbols'):
        for ka in kd_annots:
            if ka['type'] not in ('TDbSymbComposing', 'TDbSymbMultiLeader'):
                add_issue('symbol-not-template-native', f'{ka["handle"]}:{ka["code"]}', f'{ka["code"]} 须采用模板原生天正标注对象（TDbSymbComposing/TDbSymbMultiLeader），禁止普通文字替身')
    if req_sec2_layers:
        for ka in kd_annots:
            if ka['layer'] != AC_LAYER:
                add_issue('symbol-layer-mismatch', f'{ka["handle"]}:{ka["code"]}', f'{ka["code"]} 须按第二部分归入 {AC_LAYER} 图层，当前为 {ka["layer"] or "空"}')
        for row in model_rows or ():
            if row.get('type') == 'AcDbBlockReference':
                bname = re.sub(r'^\$\d+\$', '', str(row.get('blockName') or ''))
                layer = str(row.get('layer') or '')
                if bname in SECTION2_AC_BLOCKS and layer != AC_LAYER:
                    add_issue('symbol-layer-mismatch', row.get('handle') or bname, f'空调块 {bname} 须归入 {AC_LAYER} 图层，当前为 {layer or "空"}')
                elif bname in SECTION2_KB_BLOCKS and layer != KB_LAYER:
                    add_issue('symbol-layer-mismatch', row.get('handle') or bname, f'厨卫留洞块 {bname} 须归入 {KB_LAYER} 图层，当前为 {layer or "空"}')
    for item in spec.get('kitchenBathHoles', ()):
        code = _norm(item.get('code', '')).upper()
        if item.get('pending'):
            reason = str(item.get('pendingReason') or '').strip()
            if not reason:
                add_issue('kb-hole-missing', f'{item.get("room", "")}:{code}', f'{code} 标记待核时须写明待确认原因')
            pending_items.append({'floor': item.get('floor'), 'room': item.get('room'), 'code': code, 'reason': reason})
            continue
        pt = item.get('point')
        matches = [
            a for a in hole_annots
            if a['code'] == code and (
                not pt or (math.dist(a['tip'], pt[:2]) <= PAIR_TOLERANCE_MM if a['tip'] is not None else
                           a['center'] is not None and math.dist(a['center'], pt[:2]) <= 1500.0)
            )
        ]
        if not matches:
            add_issue('kb-hole-missing', f'{item.get("room", "")}:{code}', f'第 {item.get("floor")} 层 {item.get("room", "")} 缺少 {code} 留洞标注')
        else:
            if req_native_sym and not any(m['type'] in ('TDbSymbComposing', 'TDbSymbMultiLeader') for m in matches):
                add_issue('symbol-not-template-native', f'{item.get("room", "")}:{code}', f'{code} 须采用模板原生天正标注对象（TDbSymbComposing/TDbSymbMultiLeader），禁止普通文字替身')
            if req_sec2_layers and not any(m['layer'] == KB_LAYER for m in matches):
                add_issue('symbol-layer-mismatch', f'{item.get("room", "")}:{code}', f'{code} 须按第二部分归入 {KB_LAYER} 图层，当前为 {matches[0]["layer"] or "空"}')
            if kitchen.host(item):
                matched_by_wall[(str(item.get('floor')), kitchen.host(item))].append((code, matches[0]))
    if matched_by_wall:
        kb_blocks = [
            r for r in (model_rows or ())
            if r.get('type') == 'AcDbBlockReference'
            and re.sub(r'^\$\d+\$', '', str(r.get('blockName') or '')) in SECTION2_KB_BLOCKS
        ]
    else:
        kb_blocks = []
    if kb_blocks:
        openings_tmp = {str(r.get('handle') or '').upper(): r for r in (model_rows or ()) if r.get('type') in ('TDbOpening', 'TDbCornerWin')}
        walls_tmp = {str(r.get('handle') or '').upper(): r for r in (model_rows or ()) if r.get('type') == 'TDbWall'}
        for item in spec.get('kitchenBathHoles', ()):
            if item.get('pending') or not kitchen.host(item):
                continue
            code = _norm(item.get('code', '')).upper()
            wall_h = kitchen.host(item)
            wrow = walls_tmp.get(wall_h)
            if not wrow:
                continue
            ws = wrow.get('wallStart') or ((wrow.get('grips') or [None])[0])
            we = wrow.get('wallEnd') or ((wrow.get('grips') or [None, None])[1])
            if not (ws and we and len(ws) >= 2 and len(we) >= 2):
                continue
            wlen = math.hypot(float(we[0]) - float(ws[0]), float(we[1]) - float(ws[1]))
            if wlen <= 1e-6:
                continue
            uw = ((float(we[0]) - float(ws[0])) / wlen, (float(we[1]) - float(ws[1])) / wlen)
            ref_pt = item.get('point')
            if not ref_pt and item.get('windowHandle'):
                wobj = openings_tmp.get(str(item['windowHandle']).upper())
                if wobj and _valid_bounds(wobj.get('bounds')):
                    ref_pt = _center(wobj['bounds'])
            if not ref_pt:
                continue
            for blk in kb_blocks:
                fp = blk.get('blockFootprint')
                if isinstance(fp, list) and len(fp) >= 4:
                    xs = [pt[0] for pt in fp]
                    ys = [pt[1] for pt in fp]
                    bctr = (sum(xs) / len(xs), sum(ys) / len(ys))
                elif _valid_bounds(blk.get('bounds')):
                    bctr = _center(blk['bounds'])
                else:
                    continue
                if bctr is None or math.hypot(bctr[0] - ref_pt[0], bctr[1] - ref_pt[1]) > 400.0:
                    continue
                u_long, ratio = None, 0.0
                if isinstance(fp, list) and len(fp) >= 4:
                    e0 = (fp[1][0] - fp[0][0], fp[1][1] - fp[0][1])
                    e1 = (fp[3][0] - fp[0][0], fp[3][1] - fp[0][1])
                    l0, l1 = math.hypot(*e0), math.hypot(*e1)
                    if l0 > 1e-6 and l1 > 1e-6:
                        ratio = max(l0, l1) / min(l0, l1)
                        vec, lmax = (e0, l0) if l0 >= l1 else (e1, l1)
                        u_long = (vec[0] / lmax, vec[1] / lmax)
                elif _valid_bounds(blk.get('bounds')):
                    b = blk['bounds']
                    dx = abs(float(b[1][0]) - float(b[0][0]))
                    dy = abs(float(b[1][1]) - float(b[0][1]))
                    if min(dx, dy) > 1e-6:
                        ratio = max(dx, dy) / min(dx, dy)
                        u_long = (1.0, 0.0) if dx >= dy else (0.0, 1.0)
                if u_long and ratio >= 1.25:
                    dot_val = abs(u_long[0] * uw[0] + u_long[1] * uw[1])
                    if dot_val > 0.7:
                        add_issue(
                            'kb-hole-block-orientation',
                            f'{item.get("room", "")}:{code}',
                            f'第 {item.get("floor")} 层 {item.get("room", "")} {code} 留洞块({blk.get("handle")}) 方向沿墙平行，未垂直穿墙（宿主墙 {wall_h}）',
                        )
    kitchen_audit = []
    pairs = kitchen.groups(spec.get('kitchenBathHoles', ()))
    wall_index = {str(r['handle']).upper():r for r in model_rows if r.get('type')=='TDbWall'}
    for (fl, wall), entries in matched_by_wall.items():
        pd23 = [(c, m) for c, m in entries if c in ('PD2', 'PD3')]
        if len(pd23) >= 2:
            handles = {m['handle'] for _, m in pd23}
            pts = [m['center'] for _, m in pd23 if m['center'] is not None]
            if len(handles) < len(pd23) or (len(pts) >= 2 and math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]) < 50.0):
                add_issue('kb-hole-merged-leader', f'{fl}:{wall}', f'第 {fl} 层同墙 {wall} 上的 PD2 与 PD3 须分孔分别引注，不得合用同一点位')

            expected = pairs.get((fl,wall))
            if expected and len(pd23) == len(expected):
                # The native grips, not the approved draft or the route report, are authoritative.
                dirs = [m['direction'] for _,m in pd23]
                normal = kitchen.outward(wall_index.get(wall),expected,heater_evidence,
                                          float(spec.get('mmPerUnit') or 1))
                parallel = kitchen.parallel(dirs)
                outward = (all(d and sum(x*y for x,y in zip(d,normal))>1e-4 for d in dirs)
                           if normal else None)
                kitchen_audit.append(dict(floor=fl,wall=wall,handles=sorted(handles),
                                           directions=dirs,parallel=parallel,outward=outward))
                if not parallel or outward is False or (strict and outward is None):
                    reason = ('无法读回原生夹点' if not all(dirs) else
                              '引线首段不平行或方向相反' if not parallel else
                              '无法核实厨房外侧' if outward is None else '引线未朝墙外')
                    add_issue('kb-hole-leader-direction', f'{fl}:{wall}',
                              f'第 {fl} 层同墙 {wall} 的 PD2、PD3 {reason}，对象 {sorted(handles)}')

    # 3a-2. Kitchen water heater placement & mandatory sync PD2 check + bathroom PD1 window-center check
    from p0_openings import opening_spans
    openings_by_handle = {str(r.get('handle') or '').upper(): r for r in (model_rows or ()) if r.get('type') in ('TDbOpening', 'TDbCornerWin')}
    wall_rows = {str(r.get('handle') or '').upper(): r for r in model_rows or () if r.get('type') == 'TDbWall'}
    wh_list = spec.get('waterHeaters') or ()
    if spec.get('requireKitchenWaterHeater') and not wh_list:
        add_issue('water-heater-missing', '热水器', '厨房须靠墙角布置热水器位（waterHeaters）并同步补充燃气孔 PD2')
    from plan_heater_inventory import active_pd2
    from plan_physical_checks import _floor
    non_pending_pd2_floors = {_floor(h.get("floor")) for h in active_pd2(spec)}
    wh_box_rows = [
        r for r in (model_rows or ())
        if r.get('layer') == WATER_HEATER_LAYER and _valid_bounds(r.get('bounds'))
    ]
    wh_r_texts = [
        (row, ctr) for row, val, _, ctr in all_texts
        if _norm(val).upper() == 'R' and ctr is not None
    ]
    if strict:
        from plan_heater_inventory import check_heaters
        check_heaters(model_rows, spec, heater_evidence, add_issue)
    for wh in wh_list:
        wpt = wh.get('center')
        wfl = wh.get('floor')
        if wpt and len(wpt) >= 2:
            found_box = any(
                _center(r['bounds']) is not None and math.hypot(_center(r['bounds'])[0] - wpt[0], _center(r['bounds'])[1] - wpt[1]) <= 800.0
                for r in wh_box_rows
            )
            found_r = any(
                math.hypot(ctr[0] - wpt[0], ctr[1] - wpt[1]) <= 800.0
                for _, ctr in wh_r_texts
            )
            if not (found_box or found_r):
                add_issue('water-heater-missing', f'第{wfl}层热水器', f'第 {wfl} 层厨房热水器（1AD6/R）未在预期墙角位置落图')
        if _floor(wfl) not in non_pending_pd2_floors:
            add_issue('water-heater-missing-pd2', f'第{wfl}层PD2', f'第 {wfl} 层已布置厨房热水器，须同步补充非待核燃气排气孔 PD2')
    for item in spec.get('kitchenBathHoles', ()):
        if item.get('pending'):
            continue
        code = _norm(item.get('code', '')).upper()
        win_h = str(item.get('windowHandle') or '').upper()
        if code == 'PD1' and win_h:
            op_row = openings_by_handle.get(win_h)
            pt = item.get('point')
            if op_row is None:
                add_issue('kb-hole-not-on-window', f'{item.get("room", "")}:PD1', f'卫生间 PD1 指定的窗户对象 {win_h} 未找到')
            elif pt:
                # A caption can extend far beyond the jambs and shift the entity bounds.
                spans = opening_spans(op_row)
                if op_row['type'] == 'TDbCornerWin':
                    from p1_room_review import _opening_span
                    host = wall_rows.get(str(item.get('wall') or '').upper())
                    selected = _opening_span(op_row, host)
                    spans = [selected[0]] if selected else []
                wctr = spans[0].interpolate(0.5, normalized=True).coords[0] if len(spans) == 1 else None
                if 'approvedWindowSegment' in item:
                    # The independent P1 check verifies ownership and the actual opening.
                    wctr = _center(item['approvedWindowSegment'])
                if wctr is None:
                    add_issue('kb-hole-not-on-window', f'{win_h}:PD1', '缺少可测的窗洞两端夹点或已确认窗段。')
                elif math.hypot(wctr[0] - pt[0], wctr[1] - pt[1]) > 250.0:
                    add_issue('kb-hole-not-on-window', f'{item.get("room", "")}:PD1', f'卫生间 PD1 未居中置于窗户 {win_h} 上（偏移 {round(math.hypot(wctr[0] - pt[0], wctr[1] - pt[1]), 1)} mm）')

    # 3b. Entry door FMD check
    for door_item in spec.get('entryDoorFMD', ()):
        if door_item.get('pending'):
            reason = str(door_item.get('pendingReason') or '').strip()
            if not reason:
                add_issue('entry-door-not-fmd', door_item.get('handle') or door_item.get('location', '入户门'), '入户防盗门标记待核时须写明待确认原因')
            pending_items.append({'floor': door_item.get('floor', 1), 'room': door_item.get('location', '入户门'), 'code': 'FMD', 'reason': reason})
            continue
        dh = str(door_item.get('handle') or '').upper()
        dpt = door_item.get('point')
        op_row = openings_by_handle.get(dh)
        if op_row is None and dpt:
            op_row = next(
                (r for r in openings_by_handle.values()
                 if _valid_bounds(r.get('bounds')) and _center(r.get('bounds')) is not None
                 and math.hypot(_center(r.get('bounds'))[0] - dpt[0], _center(r.get('bounds'))[1] - dpt[1]) <= 1200.0),
                None,
            )
        if op_row is None:
            add_issue('entry-door-not-fmd', dh or door_item.get('location', '入户门'), '未找到入户防盗门 TDbOpening 对象')
            continue
        cand_labels = []
        if op_row.get('openingLabel'):
            cand_labels.append(_norm(op_row['openingLabel']).upper())
        for part in op_row.get('parts') or ():
            if part.get('kind', 'text') == 'text' and part.get('value'):
                cand_labels.append(_norm(part['value']).upper())
        exp_code = _norm(door_item.get('expectedCode') or '').upper()
        if not any(lbl.startswith('FMD') for lbl in cand_labels):
            add_issue('entry-door-not-fmd', dh or ','.join(cand_labels), f'入户门未使用 FMD 防盗门编号（当前：{cand_labels or ["空"]}）')
        elif exp_code and exp_code not in cand_labels:
            add_issue('entry-door-not-fmd', dh or exp_code, f'入户防盗门编号与约定不符：期望 {exp_code}，当前 {cand_labels}')
    if strict and not spec.get('entryDoorFMD') and not spec.get('allowNoEntryDoorFMD'):
        for op_h, op_row in openings_by_handle.items():
            labels = []
            if op_row.get('openingLabel'):
                labels.append(_norm(op_row['openingLabel']).upper())
            for part in op_row.get('parts') or ():
                if part.get('kind', 'text') == 'text' and part.get('value'):
                    labels.append(_norm(part['value']).upper())
            if any(lbl.startswith('FMD') for lbl in labels):
                continue
            grips = op_row.get('grips') or ()
            wide_by_grips = (
                len(grips) >= 3
                and isinstance(grips[1], (list, tuple)) and len(grips[1]) >= 2
                and isinstance(grips[2], (list, tuple)) and len(grips[2]) >= 2
                and math.hypot(grips[2][0] - grips[1][0], grips[2][1] - grips[1][1]) >= 1500.0
                and any(lbl.startswith('M') for lbl in labels)
            )
            wide_by_code = any(_WIDE_PLAIN_DOOR_RE.match(lbl) for lbl in labels)
            if wide_by_code or wide_by_grips:
                add_issue('entry-door-not-fmd', op_h or ','.join(labels), f'终版检出大宽度普通门号 {labels}，疑似主/次入户门未改为 FMD 防盗门或未纳入 entryDoorFMD 核对')

    # 4. Indoor stairs up/down & outdoor brick steps
    outdoor_step_zones = [
        (step.get('point'), max(1800.0, float(step.get('widthMM') or 0.0) * 0.55 + 600.0))
        for step in spec.get('outdoorSteps', ())
        if isinstance(step.get('point'), (list, tuple)) and len(step['point']) >= 2
    ]
    dir_texts = [
        (val.strip(), ctr)
        for row, val, _, ctr in all_texts
        if val.strip() in ('上', '下')
        and not (
            row.get('type') == 'TDbSymbArrow'
            and row.get('layer') == 'DIM_SYMB'
            and ctr is not None
            and any(math.hypot(ctr[0] - pt[0], ctr[1] - pt[1]) <= rad for pt, rad in outdoor_step_zones)
        )
    ]
    stairs_cfg = spec.get('stairs') or ()
    floors_in_stairs = [s.get('floor') for s in stairs_cfg if isinstance(s.get('floor'), (int, float))]
    max_stair_floor = max(floors_in_stairs) if floors_in_stairs and len(floors_in_stairs) == len(stairs_cfg) else None
    has_explicit_top = any(s.get('isTopFloor') for s in stairs_cfg)
    from stair_clearance import audit as audit_stair_clearance
    for stair in stairs_cfg:
        audit_stair_clearance(stair, model_rows, add_issue, pending_items)
        s_bounds = stair.get('bounds')
        if (strict or spec.get('requireNativeStair')) and not spec.get('allowLineworkStair') and not stair.get('allowLineworkStair'):
            sh = str(stair.get('handle') or '').upper()
            matched_native = any(
                (sh and str(ns.get('handle') or '').upper() == sh)
                or (
                    _valid_bounds(s_bounds) and _valid_bounds(ns.get('bounds'))
                    and _boxes_intersect(
                        [min(ns['bounds'][0][0], ns['bounds'][1][0]), min(ns['bounds'][0][1], ns['bounds'][1][1]),
                         max(ns['bounds'][0][0], ns['bounds'][1][0]), max(ns['bounds'][0][1], ns['bounds'][1][1])],
                        [min(s_bounds[0][0], s_bounds[1][0]), min(s_bounds[0][1], s_bounds[1][1]),
                         max(s_bounds[0][0], s_bounds[1][0]), max(s_bounds[0][1], s_bounds[1][1])],
                        pad=800.0,
                    )
                )
                for ns in native_stairs
            )
            if not matched_native:
                add_issue(
                    'stair-not-tianzheng-native',
                    stair.get('handle') or f'第{stair.get("floor")}层楼梯',
                    f'第 {stair.get("floor")} 层楼梯缺少对应天正原生楼梯对象（TDbRectStair/TDbMultiStair/TDbArcStair），禁止沿用普通踏步线',
                )
        explicit_top = bool(stair.get('isTopFloor'))
        inferred_top = (
            spec.get('topFloorStairToRoof') is False
            and not has_explicit_top
            and max_stair_floor is not None
            and stair.get('floor') == max_stair_floor
        )
        forbid_up = (
            explicit_top and (stair.get('goesToRoof') is False or (stair.get('goesToRoof') is None and spec.get('topFloorStairToRoof') is False))
        ) or (inferred_top and stair.get('goesToRoof') is not True)
        if forbid_up:
            up_hits = [
                1 for v, c in dir_texts
                if v == '上' and (not _valid_bounds(s_bounds) or _point_in_bounds(c, s_bounds, margin=600.0))
            ]
            if '上' in (stair.get('expectedDirections') or ()) or up_hits:
                add_issue('stair-direction-unexpected', stair.get('handle', '顶层楼梯'), '顶层不上屋面楼梯禁止标“上”，仅标“下”')
        for direction in stair.get('expectedDirections', ()):
            hits = [
                1 for v, c in dir_texts
                if v == direction and (not _valid_bounds(s_bounds) or _point_in_bounds(c, s_bounds, margin=600.0))
            ]
            if not hits:
                add_issue('stair-direction-missing', stair.get('handle', '楼梯'), f'第 {stair.get("floor")} 层楼梯缺少“{direction}”方向标识')
            elif len(hits) > 1:
                add_issue('stair-direction-duplicate', stair.get('handle', '楼梯'), f'第 {stair.get("floor")} 层楼梯“{direction}”标识重复（{len(hits)} 处），疑似叠画')

    audit_outdoor_steps_and_columns(model_rows, spec, all_texts, add_issue, pending_items, strict=strict)

    # 5. Drainage slopes & rainwater standpipe sequence (order-independent 1-to-1 slope label matching)
    inventory = 'drainageInventory' in spec
    slope_test = _is_slope_text
    if inventory:
        from p0_drainage import _is_slope_text as slope_test
    slope_texts = [(_norm(val), ctr) for row, val, _, ctr in _iter_model_texts(model_rows, visible_only=True) if slope_test(val, row)]
    for zone in spec.get('drainageZones', ()):
        z_name = zone.get('name', '排水区')
        s_el, e_el = zone.get('startElevation'), zone.get('endElevation')
        if isinstance(s_el, (int, float)) and isinstance(e_el, (int, float)) and s_el <= e_el:
            add_issue('drainage-reverse-slope', z_name, f'第 {zone.get("floor")} 层 {z_name} 起点标高 ({s_el}) 不高于终点 ({e_el})，存在反坡')
    for zone, exp_slope in _unmatched_slope_zones(spec.get('drainageZones', ()), slope_texts, inventory=inventory):
        z_name = zone.get('name', '排水区')
        add_issue('drainage-slope-missing', z_name, f'第 {zone.get("floor")} 层 {z_name} 缺少独立坡度标注 {exp_slope}')

    obstacles = []
    from p0_openings import _floor
    from shapely.geometry import box as sbox
    for row in model_rows or ():
        if row.get('type') == 'TDbColumn' and _valid_bounds(row.get('bounds')):
            b = row['bounds']
            obstacles.append({'label': f'柱 {row.get("handle")}', 'floor': _floor(row), 'geom': sbox(b[0][0], b[0][1], b[1][0], b[1][1])})
        else:
            obstacles.extend({'label': f'门窗 {row.get("handle")}', 'floor': _floor(row), 'geom': span} for span in opening_spans(row))

    pipes = extract_rainwater_pipes(model_rows)
    if req_native_sym and pipes:
        non_native_pipes = [p['tag'] for p in pipes if p.get('type') not in ('TDbSymbMultiLeader', 'TDbSymbComposing', 'TDbSymbArrow')]
        if non_native_pipes:
            add_issue('symbol-not-template-native', ','.join(sorted(set(non_native_pipes))), f'雨水立管 {sorted(set(non_native_pipes))} 未采用模板天正原生多引线/符号对象')
    pipe_issues = check_rainwater_sequence(
        pipes,
        floor_assignments=spec.get('rainwaterPipes'),
        floor_origins=spec.get('floorOrigins'),
        obstacles=obstacles,
    )
    issues.extend(pipe_issues)
    from p0_drainage import assess_installation
    measurements=assess_installation(model_rows,spec,issues,pending_items) if strict and inventory else []
    if strict:
        issues.extend(_physical_pipes(model_rows, pipes, spec))
    from p0_drainage import collect_pending
    collect_pending(spec,pipes,strict and inventory,add_issue,pending_items)

    # 6. Roof SketchUp top-view overlay checklist & general pending items
    su_cfg = spec.get('roofSuOverlay')
    su_cfg = su_cfg if isinstance(su_cfg, dict) else {}
    if strict and type(su_cfg.get('hasSuModel')) is not bool:
        add_issue('depth-spec-incomplete', '屋顶SU核对', '终版核验须明确 roofSuOverlay.hasSuModel（true/false），禁止留空')
    if su_cfg.get('hasSuModel') is True:
        required_cats = ('主屋面', '偏屋低屋面', '栏顶/女儿墙', '下层可见投影')
        covered_cats = set(su_cfg.get('checkedCategories') or ()) | {
            (c.get('category') if isinstance(c, dict) else c) for c in (su_cfg.get('notApplicable') or ())
        }
        for cat in required_cats:
            if cat not in covered_cats:
                add_issue('roof-su-overlay-incomplete', cat, f'存在 SU 模型时，屋顶正投影尚未核对“{cat}”分类（已核或标注不适用后方可放行）')
        import p0_skp_guard
        roof_geo = p0_skp_guard.check_roof_projection_geometry(su_cfg, model_rows)
        for r_issue in roof_geo['issues']:
            if r_issue['check'] != 'roof-projection-category-missing':
                add_issue(r_issue['check'], r_issue['object'], r_issue['detail'])
    if spec.get('skpReference') or (strict and su_cfg.get('hasSuModel') and su_cfg.get('checkedCategories')):
        import p0_skp_guard
        skp_res = p0_skp_guard.check_skp_envelope_admission(
            spec.get('skpReference'), base_dir=basis_dir_path, source_sha=spec.get('_sourceSHA256'),
            require_report=bool(su_cfg.get('checkedCategories')))
        for s_issue in skp_res['issues']:
            add_issue(s_issue['check'], s_issue['object'], s_issue['detail'])
        if su_cfg.get('checkedCategories'):
            for cat in su_cfg['checkedCategories']:
                reference = (su_cfg.get('categoryGeometries') or {}).get(cat)
                if not reference or reference != (skp_res['metrics'].get('categoryGeometries') or {}).get(cat):
                    add_issue('roof-projection-geometry-unbound', cat, '屋面参考几何与锁定测量报告未核符。')

    raw_pending = spec.get('pendingItems')
    if raw_pending is None:
        raw_pending = ()
    elif isinstance(raw_pending, (str, dict)):
        raw_pending = (raw_pending,)
    elif not isinstance(raw_pending, (list, tuple)):
        raise TypeError(f'pendingItems 须为列表、字典或字符串，当前为 {type(raw_pending).__name__}')
    for p_item in raw_pending:
        if isinstance(p_item, dict):
            pending_items.append({
                'floor': p_item.get('floor'),
                'room': p_item.get('room') or p_item.get('object') or p_item.get('location') or p_item.get('handle') or '',
                **({'handle': p_item['handle']} if p_item.get('handle') else {}),
                'code': p_item.get('code') or p_item.get('category') or '待核',
                'reason': str(p_item.get('reason') or p_item.get('pendingReason') or '').strip(),
            })
        elif p_item is not None:
            text = str(p_item).strip()
            if text:
                pending_items.append({
                    'floor': None,
                    'room': '',
                    'code': '待核',
                    'reason': text,
                })

    kd_outdoor_audit = audit_kd_outdoor_interactions(model_rows)
    from return_stairs import audit as audit_return_stairs
    storeys = audit_return_stairs(spec, model_rows, add_issue, strict)
    return {
        'contract': CONTRACT,
        'verified': not issues,
        'issues': issues,
        'titleblockFieldsByLayout': titleblock_fields_by_layout,
        'kdOutdoorAudit': kd_outdoor_audit,
        'kitchenLeaderAudit': kitchen_audit,
        'returnStairAudit': storeys,
        'pendingItems': pending_items,
        'counts': dict(Counter(item['check'] for item in issues)),
        'supportMeasurements':measurements,
        'stairSideComparisons':[{'key':s.get('key'),'comparison':s['sideComparison']}
                                for s in stairs_cfg if s.get('sideComparison')],
        'rainwaterPipesFound': sorted({p['tag'] for p in pipes}),
    }


from plan_depth_paper_audit import (
    _paper_category,
    _paper_objects,
    _sheet_clearance,
    audit_kd_outdoor_interactions,
    check_print_collisions,
)





