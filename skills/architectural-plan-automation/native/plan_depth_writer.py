"""Writer-side SourcePlan constructionDepth fragment builder extracted from plan_construction_depth."""
import math
from pathlib import Path


_DEFAULT_HOLE_DIAM = {'PD1': 120.0, 'PD2': 80.0, 'PD3': 160.0}


def build_plan_fragment(depth_spec, plan_spec=None):
    """Validate constructionDepth rules before CAD write and build the SourcePlan job fragment."""
    import plan_construction_depth as _pcd
    _norm = _pcd._norm
    _cn_int = _pcd._cn_int
    _norm_box2d = _pcd._norm_box2d
    _pipe_annotation = _pcd._pipe_annotation
    check_rainwater_sequence = _pcd.check_rainwater_sequence
    check_bottom_strip_placement = _pcd.check_bottom_strip_placement
    validate_bottom_strip_replacements = _pcd.validate_bottom_strip_replacements
    KB_LAYER, KB_LAYER_ACI = _pcd.KB_LAYER, _pcd.KB_LAYER_ACI
    WATER_HEATER_LAYER, WATER_HEATER_LAYER_ACI = _pcd.WATER_HEATER_LAYER, _pcd.WATER_HEATER_LAYER_ACI
    AC_LAYER, AC_LAYER_ACI = _pcd.AC_LAYER, _pcd.AC_LAYER_ACI
    DEFAULT_RAINWATER_RADIUS_MM = _pcd.DEFAULT_RAINWATER_RADIUS_MM
    TEMPLATE_DWG = _pcd.TEMPLATE_DWG
    BOTTOM_STRIP_DEFAULT_BOXES = _pcd.BOTTOM_STRIP_DEFAULT_BOXES
    SECTION2_CALLOUT_DONORS = _pcd.SECTION2_CALLOUT_DONORS
    SECTION2_HOLE_BLOCK_DONORS = _pcd.SECTION2_HOLE_BLOCK_DONORS
    SECTION2_RAINWATER_CALLOUT_DONOR = _pcd.SECTION2_RAINWATER_CALLOUT_DONOR
    SECTION2_AC_UNIT_DONORS = _pcd.SECTION2_AC_UNIT_DONORS
    SECTION2_WATER_HEATER_BOX_DONOR = _pcd.SECTION2_WATER_HEATER_BOX_DONOR
    SECTION2_WATER_HEATER_TEXT_DONOR = _pcd.SECTION2_WATER_HEATER_TEXT_DONOR
    BOTTOM_STRIP_DONORS = _pcd.BOTTOM_STRIP_DONORS
    spec = depth_spec or {}
    plan = plan_spec or {}
    bs = spec.get('bottomStrip') or {}
    ta = spec.get('titleAndArea') or {}

    if bs.get('required', True) and (bs.get('enforceNotesOnBuild') or not spec.get('isDraft')):
        if not str(bs.get('doorJambText') or '').strip():
            raise ValueError('bottomStrip.doorJambText 门垛说明未填写，禁止写图')
        if not str(bs.get('exteriorWallThicknessText') or '').strip():
            raise ValueError('bottomStrip.exteriorWallThicknessText 外墙厚说明未填写，禁止写图')

    for sheet in ta.get('sheets', ()):
        d_title = _norm(sheet.get('drawingTitle', ''))
        t_title = _norm(sheet.get('titleblockTitle', ''))
        if ta.get('requireTitleblockMatch', True) and d_title and t_title and d_title != t_title:
            raise ValueError(f'图名「{sheet.get("drawingTitle")}」与图签「{sheet.get("titleblockTitle")}」不一致')
        if sheet.get('isRoof') and sheet.get('areaTexts'):
            raise ValueError(f'屋顶平面 {sheet.get("layout", "")} 禁止列写建筑面积指标')

    for zone in spec.get('drainageZones', ()):
        if 'drainageInventory' in spec and not zone.get('pending'):
            from p0_drainage import slope
            slope(dict(zone))
        s_el, e_el = zone.get('startElevation'), zone.get('endElevation')
        if isinstance(s_el, (int, float)) and isinstance(e_el, (int, float)) and s_el <= e_el:
            raise ValueError(f'排水区 {zone.get("name", "")} 存在反坡（{s_el} <= {e_el}）')

    for step in spec.get('outdoorSteps', ()):
        if step.get('isRamp'):
            continue
        risers = step.get('risers')
        if risers is None:
            continue
        if step.get('treadLines') is not None and int(risers) >= 2 and int(step['treadLines']) != int(risers) - 1:
            raise ValueError(f'室外台阶 {step.get("location", "")} 踏面数 {step["treadLines"]} 与踢面数 {risers}-1 不符（C03）')
        if int(risers) == 1 and '一等分高' in str(step.get('materialOverride') or ''):
            raise ValueError(f'单级踏步 {step.get("location", "")} 禁止出现“一等分高”')

    pipe_issues = check_rainwater_sequence(
        None,
        floor_assignments=spec.get('rainwaterPipes'),
        floor_origins=spec.get('floorOrigins'),
    )
    if pipe_issues:
        raise ValueError(' / '.join(i['detail'] for i in pipe_issues))

    layer_specs = [
        {'name': 'A-表格', 'aci': int(bs.get('gridACI', 50)), 'weight': 18},
        {'name': KB_LAYER, 'aci': KB_LAYER_ACI, 'weight': 18},
        {'name': WATER_HEATER_LAYER, 'aci': WATER_HEATER_LAYER_ACI, 'weight': 18},
        {'name': AC_LAYER, 'aci': AC_LAYER_ACI, 'weight': 18},
        {'name': 'A-楼梯标识', 'aci': 7, 'weight': 18},
        {'name': 'A-排水坡向', 'aci': 7, 'weight': 18},
        {'name': 'A-雨水立管', 'aci': 4, 'weight': 25},
    ]

    explicit_template = spec.get('constructionTemplateDwg') or plan.get('constructionTemplateDwg') or ''
    template_dwg = explicit_template or TEMPLATE_DWG
    is_std_template = (Path(template_dwg).name == TEMPLATE_DWG)
    req_hole_donor = (
        bool(spec.get('requireTemplateNativeSymbols'))
        and bool(explicit_template)
        and not spec.get('allowFallbackPrimitiveDraw')
    )
    req_pipe_donor = req_hole_donor
    holes = []
    for item in spec.get('kitchenBathHoles', ()):
        if item.get('pending') or not item.get('point'):
            continue
        code = _norm(item.get('code', '')).upper()
        donor = item.get('donor') or (SECTION2_CALLOUT_DONORS.get(code, '') if is_std_template else '')
        hole_block_donor = item.get('holeBlockDonor') or (SECTION2_HOLE_BLOCK_DONORS.get(code, '') if is_std_template else '')
        if req_hole_donor and not donor:
            raise ValueError(f'启用 requireTemplateNativeSymbols 且提供模板 DWG 时，厨卫留洞 {item.get("code", "")} 须填写模板对象句柄 donor')
        pt = [float(item['point'][0]), float(item['point'][1])]
        leader = item.get('leader') or [pt, [pt[0] + 600.0, pt[1] + 600.0], [pt[0] + 1000.0, pt[1] + 600.0]]
        label_at = item.get('labelAt') or [leader[-1][0] + 20.0, leader[-1][1] - 120.0]
        holes.append({
            'code': code,
            'layer': item.get('layer') or (AC_LAYER if code.startswith('KD') else KB_LAYER),
            'point': pt,
            'diameterMM': float(item.get('diameterMM') or _DEFAULT_HOLE_DIAM.get(code, 100.0)),
            'leader': leader,
            'labelAt': label_at,
            'textHeight': float(item.get('textHeight') or 250.0),
            'donor': donor,
            'holeBlockDonor': hole_block_donor,
            'rotation': float(item.get('rotation') or 0.0),
            'scale': float(item.get('scale') or 1.0),
        })

    arrows = []
    for stair in spec.get('stairs', ()):
        if stair.get('directionArrows'):
            for arr in stair['directionArrows']:
                arrows.append({
                    'kind': 'stair',
                    'value': arr.get('value', ''),
                    'layer': arr.get('layer') or 'A-楼梯标识',
                    'start': arr['start'],
                    'end': arr['end'],
                    'labelAt': arr.get('labelAt') or arr['end'],
                    'textHeight': float(arr.get('textHeight') or 250.0),
                    'donor': arr.get('donor') or '',
                })
        elif stair.get('arrowStart') and stair.get('arrowEnd'):
            dirs = stair.get('expectedDirections') or ['上']
            arrows.append({
                'kind': 'stair',
                'value': str(dirs[0]),
                'layer': stair.get('layer') or 'A-楼梯标识',
                'start': stair['arrowStart'],
                'end': stair['arrowEnd'],
                'labelAt': stair.get('labelAt') or stair['arrowEnd'],
                'textHeight': float(stair.get('textHeight') or 250.0),
                'donor': stair.get('donor') or '',
            })

    for step in spec.get('outdoorSteps', ()):
        if not step.get('point'):
            continue
        risers = step.get('risers')
        if step.get('isRamp'):
            note = step.get('materialOverride') or '坡道'
        elif risers == 1:
            note = '上'
        elif risers is not None and int(risers) >= 2:
            note = step.get('materialOverride') or f'砖砌踏步，{_cn_int(int(risers))}等分高'
        else:
            continue
        pt = [float(step['point'][0]), float(step['point'][1])]
        step_arrow = {
            'kind': 'step',
            'value': note,
            'arrowLabel': step.get('arrowLabel') or '上',
            'layer': step.get('layer') or 'DIM_SYMB',
            'start': pt,
            'end': step.get('endPoint') or [pt[0], pt[1] + 600.0],
            'labelAt': step.get('labelAt') or [pt[0] + 650.0, pt[1]],
            'textHeight': float(step.get('textHeight') or 250.0),
            'donor': step.get('donor') or '',
        }
        lateral = step.get('arrowShiftMM', 0)
        if lateral:
            end = step.get('endPoint')
            width = step.get('widthMM')
            if (not end or type(width) not in (int,float) or type(lateral) not in (int,float)
                    or not all(math.isfinite(v) for v in (width,lateral))
                    or abs(lateral) >= width/2 or math.dist(pt, end[:2]) <= .01):
                raise ValueError('箭头须在真实台阶宽度内平移，且保留测站中心和上行方向')
            dx,dy = end[0]-pt[0], end[1]-pt[1]
            mult = lateral/math.hypot(dx,dy)
            for key in ('start','end','labelAt'):
                x,y = step_arrow[key][:2]
                step_arrow[key] = [x+dy*mult,y-dx*mult]
        if step.get('noteLeader'):
            step_arrow['noteLeader'] = step['noteLeader']
        if step.get('noteDonor'):
            step_arrow['noteDonor'] = step['noteDonor']
        arrows.append(step_arrow)

    for zone in spec.get('drainageZones', ()):
        if (zone.get('freeDrainage') and ('drainageInventory' not in spec or not zone.get('slope'))) or not (zone.get('arrowStart') and zone.get('arrowEnd')):
            continue
        arrows.append({
            'kind': 'slope',
            'value': str(zone.get('slope') or '').replace('：',':').replace('∶',':') if 'drainageInventory' in spec else str(zone.get('slope') or ''),
            'layer': zone.get('layer') or 'A-排水坡向',
            'start': zone['arrowStart'],
            'end': zone['arrowEnd'],
            'labelAt': zone.get('labelAt') or [
                (zone['arrowStart'][0] + zone['arrowEnd'][0]) * 0.5,
                (zone['arrowStart'][1] + zone['arrowEnd'][1]) * 0.5,
            ],
            'textHeight': float(zone.get('textHeight') or 250.0),
            'donor': zone.get('donor') or '',
        })

    pipes = []
    for pipe in spec.get('rainwaterPipes', ()):
        if pipe.get('freeDrainage') or not pipe.get('point'):
            continue
        pipe_donor = pipe.get('donor') or (SECTION2_RAINWATER_CALLOUT_DONOR if is_std_template else '')
        if req_pipe_donor and not pipe_donor:
            raise ValueError(f'启用 requireTemplateNativeSymbols 且提供模板 DWG 时，雨水立管 {pipe.get("tag", "")} 须填写模板对象句柄 donor')
        pt = [float(pipe['point'][0]), float(pipe['point'][1])]
        leader, label_at = _pipe_annotation(pipe)
        pipes.append({
            'tag': _norm(pipe.get('tag', '')).upper(),
            'layer': pipe.get('layer') or 'A-雨水立管',
            'point': pt,
            'radiusMM': float(pipe.get('radiusMM') or DEFAULT_RAINWATER_RADIUS_MM),
            'leader': leader,
            'labelAt': label_at,
            'textHeight': float(pipe.get('textHeight') or 250.0),
            'donor': pipe_donor,
        })

    template_clones = list(spec.get('templateClones') or ())
    for ac_sym in spec.get('acSymbols', ()):
        pt = ac_sym.get('point')
        if not pt or len(pt) < 2:
            continue
        kind = ac_sym.get('kind') or ''
        ac_donor = ac_sym.get('donor') or (SECTION2_AC_UNIT_DONORS.get(kind, '') if is_std_template else '')
        if not ac_donor:
            raise ValueError(f'未知空调符号类型或缺少模板对象句柄 donor：{kind}')
        template_clones.append({
            'handle': ac_donor,
            'layer': ac_sym.get('layer') or AC_LAYER,
            'anchor': [float(pt[0]), float(pt[1])],
            'rotation': float(ac_sym.get('rotation') or 0.0),
            'scale': float(ac_sym.get('scale') or 1.0),
            'normalizeBlockScale': True,
        })

    paper_sheets = []
    default_table = bs.get('bottomStripTable')
    for sheet in ta.get('sheets', ()):
        model_origin = sheet.get('modelOrigin')
        default_mirror = bool(bs.get('requireModelVisibility', False) and model_origin)
        mirror = bool(sheet.get('mirrorToModelSpace', default_mirror))
        if mirror and not (isinstance(model_origin, (list, tuple)) and len(model_origin) >= 2):
            raise ValueError(f'图幅 {sheet.get("layout", "")} 开启 mirrorToModelSpace 时须提供 modelOrigin 坐标')
        orient = str(sheet.get('bottomStripOrientation') or bs.get('orientation') or 'horizontal').lower()
        has_table_override = bool(sheet.get('bottomStripTable') or default_table)
        if sheet.get('bottomStripDonor'):
            strip_donor = sheet['bottomStripDonor']
        elif has_table_override:
            strip_donor = ''
        elif orient == 'vertical':
            strip_donor = bs.get('verticalDonorHandle') or (BOTTOM_STRIP_DONORS['vertical'] if is_std_template else '')
        else:
            strip_donor = bs.get('donorHandle') or (BOTTOM_STRIP_DONORS.get(orient, '1648') if is_std_template else '')
        default_box = list(BOTTOM_STRIP_DEFAULT_BOXES.get(orient, BOTTOM_STRIP_DEFAULT_BOXES['horizontal']))
        strip_box = (
            sheet.get('bottomStripBox')
            or (bs.get('verticalPaperBox') if orient == 'vertical' else bs.get('paperBox'))
            or default_box
        )
        strip_replacements = dict(sheet.get('bottomStripReplacements') or {})
        repl_issues = validate_bottom_strip_replacements(strip_replacements)
        if repl_issues:
            raise ValueError(' / '.join(i['detail'] for i in repl_issues))
        vp_box = sheet.get('viewportPaperBox')
        ps_key = str(sheet.get('paperSize') or '').upper()
        _sheet_dims = {'A0': (1189.0, 841.0), 'A1': (841.0, 594.0), 'A2': (594.0, 420.0), 'A3': (420.0, 297.0), 'A4': (297.0, 210.0)}.get(ps_key)
        if vp_box or (sheet.get('bottomStripBox') and _sheet_dims):
            chk_box = list(strip_box)
            if len(chk_box) == 3:
                chk_box = [chk_box[0], chk_box[1], chk_box[2], chk_box[1] + (55.0 if orient == 'horizontal' else 380.0)]
            place_issues = check_bottom_strip_placement(
                chk_box,
                vp_box,
                sheet_bounds=([[0.0, 0.0], list(_sheet_dims)] if _sheet_dims else None),
                layout=sheet.get('layout') or '',
                block_name=orient,
            )
            if place_issues:
                raise ValueError(' / '.join(i['detail'] for i in place_issues))
        pending_cell = sheet.get('pendingProjectCodeCell')
        if pending_cell is not None:
            identity = ta.get('projectIdentity') or spec.get('projectIdentity') or {}
            if (not isinstance(pending_cell, dict) or set(pending_cell) != {'value', 'blankBox'} or
                    pending_cell.get('value') != '待核' or not sheet.get('layout') or not sheet.get('titleblockDwg')):
                raise ValueError('项目编号待核栏须在有图签的指定布局明确给出待核及纸面空白范围。')
            if sheet.get('projectCode') or identity.get('projectCode'):
                raise ValueError('已有核定项目编号，不能采用项目编号待核栏。')
            box = pending_cell['blankBox']
            if (not isinstance(box, (tuple, list)) or len(box) != 4 or
                    any(type(x) not in (int, float) or not math.isfinite(x) for x in box) or
                    box[2] - box[0] < 36 or box[3] - box[1] < 8):
                raise ValueError('项目编号待核栏的纸面空白范围无效。')
            viewport = _norm_box2d(vp_box)
            if viewport and (box[0] <= viewport[2] and box[2] >= viewport[0] and
                             box[1] <= viewport[3] and box[3] >= viewport[1]):
                raise ValueError('项目编号待核栏与本页模型视口范围重叠。')
        from native_title import uses_native_group
        title_handle = str(sheet.get('titleSourceHandle') or '').strip()
        paper_sheets.append({
            'layout': sheet.get('layout') or '',
            'paperSize': sheet.get('paperSize') or '',
            'titleblockDwg': sheet.get('titleblockDwg') or '',
            'replaceDefaultBorder': bool(sheet.get('replaceDefaultBorder', bool(sheet.get('titleblockDwg')))),
            'titleblockAttributes': dict(sheet.get('titleblockAttributes') or {}),
            **({'pendingProjectCodeCell': pending_cell} if pending_cell is not None else {}),
            'drawingTitle': sheet.get('drawingTitle') or '',
            **({'areaSourceHandle': sheet.get('areaSourceHandle') or ''} if uses_native_group(sheet) else {}),
            'titleSourceHandle': title_handle,
            'insertTitleGroup':bool(sheet.get('insertTitleGroup')),
            'titleCenterX':sheet.get('titleCenterX',0),
            'titleSourceStatus': 'unverified_handle' if title_handle else 'missing_native_source',
            'titleModelUnitsPerPaperMM': sheet.get('titleModelUnitsPerPaperMM') or 0,
            'drawingScale': sheet.get('drawingScale') or '1:100',
            'titleAt': sheet.get('titleAt') or [395.0, 101.0],
            'areaLines': [] if sheet.get('isRoof') else list(sheet.get('areaTexts') or ()),
            'bottomStripDonor': strip_donor,
            'bottomStripBox': strip_box,
            'bottomStripReplacements': strip_replacements,
            'bottomStripExtraNote': sheet.get('bottomStripExtraNote') or bs.get('extraNote') or (
                'Y为雨水立管，箭头示排水坡向。' if bs.get('orientation')=='vertical' and
                (spec.get('rainwaterPipes') or spec.get('drainageZones')) else ''),
            'bottomStripTable': sheet.get('bottomStripTable') or default_table,
            'mirrorToModelSpace': mirror,
            'modelOrigin': model_origin,
        })

    water_heaters = []
    from plan_heater_inventory import active_pd2
    from plan_physical_checks import _floor
    non_pending_pd2_floors = {_floor(h.get("floor")) for h in active_pd2(spec)}
    for wh in spec.get('waterHeaters', ()):
        ctr = wh.get('center')
        if not ctr or len(ctr) < 2:
            continue
        wfl = wh.get('floor')
        if wfl is not None and _floor(wfl) not in non_pending_pd2_floors:
            raise ValueError(f'第 {wfl} 层厨房已布置热水器，须同步补充非待核燃气孔 PD2')
        water_heaters.append({
            'floor': wfl,
            'layer': wh.get('layer') or WATER_HEATER_LAYER,
            'textLayer': wh.get('textLayer') or KB_LAYER,
            'center': [float(ctr[0]), float(ctr[1])],
            'rotation': float(wh.get('rotation') or 0.0),
            'scale': float(wh.get('scale') or 1.0),
            'boxDonor': wh.get('boxDonor') or (SECTION2_WATER_HEATER_BOX_DONOR if is_std_template else ''),
            'textDonor': wh.get('textDonor') or (SECTION2_WATER_HEATER_TEXT_DONOR if is_std_template else ''),
        })

    return {
        'layerSpecs': layer_specs,
        'constructionTemplateDwg': template_dwg,
        'templateClones': template_clones,
        'kitchenBathHoles': holes,
        'waterHeaters': water_heaters,
        'slopeArrows': arrows,
        'rainwaterPipes': pipes,
        'depthPaperSheets': paper_sheets,
    }
