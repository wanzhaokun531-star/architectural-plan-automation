"""Draft skeleton builders extracted from plan_source_intake for modularity."""
from pathlib import Path
import re

from p0_openings import expected_prefix, inventory as opening_inventory
from plan_runtime_identity import read


def _psi():
    import plan_source_intake
    return plan_source_intake


_EXTRA_LAYER_SPECS = [
    {'name': 'Defpoints', 'aci': 8, 'weight': 0},
    {'name': 'PUB_DIM', 'aci': 25, 'weight': 10},
    {'name': 'DIM_ELEV', 'aci': 3, 'weight': 13},
    {'name': 'DIM_SYMB', 'aci': 3, 'weight': 13},
    {'name': 'PUB_TEXT', 'aci': 7, 'weight': 13},
    {'name': '参考-原图框', 'aci': 8, 'weight': 0},
    {'name': 'A-表格', 'aci': 50, 'weight': 13},
    {'name': 'J-PM-厨卫', 'aci': 33, 'weight': 13},
    {'name': 'J-空调机位', 'aci': 120, 'weight': 13},
    {'name': 'A-屋面', 'aci': 4, 'weight': 25},
    {'name': 'A-楼梯', 'aci': 2, 'weight': 18},
    {'name': 'A-室外构件', 'aci': 7, 'weight': 18},
    {'name': 'A-屋面分水线', 'aci': 7, 'weight': 18},
    {'name': 'A-栏杆', 'aci': 7, 'weight': 18},
]

def _default_layer_specs(skill_root=None):
    root = Path(skill_root) if skill_root else Path(__file__).resolve().parents[1]
    standard_path = root / 'assets/annotation-template/standard.json'
    specs = []
    seen = set()
    if standard_path.is_file():
        standard = read(standard_path)
        for row in standard.get('layers', []):
            name = row.get('name')
            if not name or name in seen:
                continue
            lw = row.get('lineweightA3A4MM')
            weight = int(round(float(lw) * 100)) if isinstance(lw, (int, float)) else 18
            specs.append({'name': name, 'aci': int(row.get('aci', 7)), 'weight': weight})
            seen.add(name)
    for row in _EXTRA_LAYER_SPECS:
        if row['name'] not in seen:
            specs.append(dict(row))
            seen.add(row['name'])
    return specs

def _opening_kind(raw_kind, layer=''):
    txt = str(raw_kind or '')
    if '门联窗' in txt or '组合' in txt:
        return 'unknown'
    if '洞' in txt or 'HOLE' in str(layer or '').upper():
        return 'opening'
    if '门' in txt:
        return 'door'
    if '窗' in txt:
        return 'window'
    return 'unknown'

def _suggest_blank_code(kind, width_mm, height_mm, side='unknown', door_type=''):
    if width_mm is None or height_mm is None:
        return ''
    w_r, h_r = int(round(width_mm)), int(round(height_mm))
    if w_r <= 0 or h_r <= 0 or w_r % 100 != 0 or h_r % 100 != 0:
        return ''
    prefix = expected_prefix(kind, side, door_type)
    if not prefix:
        return ''
    return f'{prefix}{w_r // 100:02d}{h_r // 100:02d}'

def build_plan_draft(source_sha, survey_data, summary, skill_root=None):
    """Build a ready-to-fill SourcePlan `plan-draft.json` skeleton from intake survey output."""
    objects = survey_data.get('objects', [])
    obj_by_handle = {str(o.get('handle', '')).upper(): o for o in objects if o.get('handle')}
    conflicts = {str(c.get('handle', '')).upper(): c for c in summary.get('openingConflicts', []) if c.get('handle')}

    walls_by_z = {}
    room_candidates = []
    column_handles = []
    stair_candidates = []
    for obj in objects:
        rx = obj.get('type', '')
        h = str(obj.get('handle', '')).upper()
        if rx == 'TDbWall':
            b = obj.get('bounds') or []
            z_mm = round(abs(b[1][2] - b[0][2]), 1) if len(b) == 2 and len(b[0]) >= 3 and len(b[1]) >= 3 else 0.0
            walls_by_z.setdefault(z_mm, []).append(h)
        elif rx in ('TDbText', 'AcDbText', 'AcDbMText') or (rx == 'AcDbBlockReference' and obj.get('isDynamicBlock')):
            geom = obj.get('geometry') or {}
            text = _psi()._dynamic_room_text(obj) if rx == 'AcDbBlockReference' else ''.join(_psi()._text_leaves(geom)).strip()
            if re.search(r'(?:卫生间|[主公客]卫|洗手间).*(?:门高|门宽|门高度|门宽度|做法|详见|[：:])', text or ''):
                continue
            if text:
                bounds = obj.get('bounds')
                center = None
                if isinstance(bounds, list) and len(bounds) == 2 and len(bounds[0]) >= 2 and len(bounds[1]) >= 2:
                    center = [
                        round((bounds[0][0] + bounds[1][0]) * 0.5, 3),
                        round((bounds[0][1] + bounds[1][1]) * 0.5, 3),
                    ]
                entry = {
                    'handle': h,
                    'type': rx,
                    'layer': obj.get('layer', ''),
                    'text': text,
                    'center': center,
                }
                if rx == 'AcDbBlockReference':
                    entry['isDynamicBlock'] = True
                room_candidates.append(entry)
        elif rx == 'TDbColumn':
            column_handles.append(h)
        elif rx in ('TDbRectStair', 'TDbMultiStair'):
            stair_candidates.append({
                'handle': h,
                'type': rx,
                'layer': obj.get('layer', ''),
                'bounds': obj.get('bounds'),
                'formFields': (survey_data.get('stairs') or {}).get(h, {}),
            })

    wall_groups = [
        {'height': z_mm, 'handles': handles}
        for z_mm, handles in sorted(walls_by_z.items())
    ]

    topology = (summary.get('constructionDepthCandidates') or {}).get('openingSideInventory')
    if topology is None:
        topology = opening_inventory(objects)
    captions = []
    for row in summary.get('openings', []):
        h = str(row.get('handle') or '').upper()
        if not h:
            continue
        kind = _opening_kind(row.get('kind'), row.get('layer', ''))
        src_code = (row.get('code') or '').strip()
        conflict = conflicts.get(h)
        suggested = ''
        needs_confirm = False
        info = topology.get(h, {})
        side = info.get('side', 'unknown')
        door_type = info.get('doorType', '')
        if conflict:
            cand = str(conflict.get('suggestedCode') or '')
            if cand and not cand.startswith('需人工确认'):
                suggested = cand
            else:
                suggested = src_code
                needs_confirm = True
        elif not src_code:
            suggested = _suggest_blank_code(kind, row.get('widthMM'), row.get('heightMM'), side, door_type)
            if not suggested:
                needs_confirm = True
        else:
            suggested = src_code

        prefix = expected_prefix(kind, side, door_type)
        if not prefix:
            needs_confirm = True
        elif suggested:
            match = _psi()._CODE_RE.fullmatch(suggested)
            if match and match.group(1).upper() != prefix:
                suggested = prefix + ''.join(match.groups()[1:])
        src_obj = obj_by_handle.get(h, {})
        grips = src_obj.get('grips') or []
        endpoints = [grips[1][:2], grips[2][:2]] if len(grips) >= 3 else None
        cap = {
            'handle': h,
            'number': suggested,
            'kind': kind,
            'side': 1,
            'edgeClearanceMM': 120,
            'newNumber': (not src_code) or bool(conflict) or suggested != src_code,
            'sourceNumber': src_code,
            'modelHeight': 250,
        }
        if endpoints is not None:
            cap['endpoints'] = endpoints
        if needs_confirm:
            cap['needsConfirmation'] = True
        captions.append(cap)

    return {
        'contract': 'plan.source-plan-draft.v1',
        'project': '',
        'sourceSHA256': source_sha,
        'autoShortDimensionAvoidance': False,
        'shortDimensionThresholdMM': 600.0,
        'layerSpecs': _default_layer_specs(skill_root),
        'donors': {'1': '359', '4': '375', '5': '8C0', '8': '364', '12': '357'},
        'walls': wall_groups,
        'excludedWalls': [],
        'verifyAllWalls': False,
        'layers': [],
        'retire': [],
        'captions': captions,
        'rooms': [],
        'axes': [],
        'dimensions': [],
        'lines': [],
        'architecturalLines': [],
        'arrows': [],
        'frames': [],
        'texts': [],
        'datums': [],
        'stairJobs': [],
        'multiFlights': [],
        'columnReplacements': [],
        'panels': [],
        'pageDetails': [],
        '_draftHints': {
            'wallHandlesByZHeight': {str(k): v for k, v in sorted(walls_by_z.items())},
            'roomCandidates': room_candidates,
            'columnHandles': column_handles,
            'stairCandidates': stair_candidates,
            'layer0AndColorOverrides': summary.get('layer0AndColorOverrides', {}),
            'furnitureBlockCandidates': summary.get('furnitureBlockCandidates', []),
            'columnOutlineCandidates': summary.get('columnOutlineCandidates', []),
            'wallGapDoorCandidates': summary.get('wallGapDoorCandidates', []),
            'acPlatformCandidates': summary.get('indoorACPlatformCandidates', []),
        },
    }

def build_review_basis_draft(source_sha, survey_data, summary, plan_draft):
    """Build a ready-to-fill `review-basis-draft.json` skeleton matching `plan-draft.json`."""
    obj_by_handle = {str(o.get('handle', '')).upper(): o for o in survey_data.get('objects', []) if o.get('handle')}
    columns = []
    for h in (plan_draft.get('_draftHints') or {}).get('columnHandles', []):
        col = obj_by_handle.get(h, {})
        geom = col.get('geometry') or {}
        verts = geom.get('vertices') or col.get('vertices') or []
        if len(verts) >= 3:
            pts2d = [v[:2] for v in verts]
            center = [
                round(sum(p[0] for p in pts2d) / len(pts2d), 3),
                round(sum(p[1] for p in pts2d) / len(pts2d), 3),
            ]
            columns.append({'view': '', 'handle': h, 'center': center, 'vertices': pts2d})
    captions = []
    for cap in plan_draft.get('captions', []):
        entry = {
            'view': '',
            'handle': cap['handle'],
            'number': cap['number'],
            'kind': cap['kind'],
            'side': cap['side'],
            'edgeClearanceMM': 120,
            'modelHeight': cap.get('modelHeight', 250),
        }
        if 'endpoints' in cap:
            entry['endpoints'] = cap['endpoints']
        captions.append(entry)
    depth_candidates = (summary or {}).get('constructionDepthCandidates') or {}
    entry_door_fmd = [
        {
            'handle': d['handle'],
            'expectedCode': '',
            'currentCode': d.get('code') or '',
            'widthMM': d.get('widthMM'),
            'heightMM': d.get('heightMM'),
            'location': '入户门候选',
        }
        for d in (depth_candidates.get('entryDoorFMDCandidates') or ())
        if d.get('handle')
    ]
    ac_rooms = []
    for item in _psi()._collect_ac_required_rooms(
        survey_data.get('objects', []),
        room_candidates=plan_draft.get('_draftHints', {}).get('roomCandidates', []),
    ):
        ac_rooms.append(
            dict(
                rooms=[dict(name=item['name'], handle=item['handle'], point=item['center'], floor=None)],
                target=item['center'],
                kind='柜' if item.get('recommendedKD') == 'KD2' else '挂',
                recommendedKD=item.get('recommendedKD'),
                noBlow=[],
                candidates=[],
            )
        )
    default_holes = {
        'KD1': {'kind': '挂', 'diameterMM': 80, 'heightMM': 2600, 'wallEdgeOffsetMM': 200},
        'KD2': {'kind': '柜', 'diameterMM': 120, 'heightMM': 200, 'wallEdgeOffsetMM': 200},
        'KD3': {'kind': '挂', 'diameterMM': 80, 'topBelowSlabMM': 100, 'wallEdgeOffsetMM': 200},
    }
    depth_draft = {
        'contract': 'plan.construction-depth.v1',
        'constructionTemplateDwg': '平面标注.dwg',
        'floorOrigins': {},
        'templateClones': [],
        'acSymbols': [],
        'requireTemplateNativeSymbols': True,
        'requireNativeStepSymbols': True,
        'requireSection2Layers': True,
        'requireNativeStair': True,
        'minClearanceMM': 1.0,
        'bottomStrip': {
            'required': True,
            'singleSourceOnly': False,
            'requireModelVisibility': True,
            'requireModelTitleblock': True,
            'requirePerSheetModelVisibility': True,
            'requireSeparateFromTitleblock': True,
            'orientation': 'horizontal',
            'donorHandle': '1648',
            'verticalDonorHandle': '17E3',
            'verticalPaperBox': [18.0, 7.6, 80.0, 412.0],
            'gridLayer': 'A-表格',
            'gridACI': 50,
            'requiredSections': ['平面图例', '房间楼面标高表', '图纸说明'],
            'doorJambText': None,
            'exteriorWallThicknessText': None,
            'requireLegendCodes': ['KD1', 'KD2', 'PD1', 'PD2', 'PD3'],
        },
        'titleAndArea': {
            'requireTitleblockMatch': True,
            'sheets': [],
        },
        'entryDoorFMD': entry_door_fmd,
        'topFloorStairToRoof': None,
        'kitchenBathHoles': [],
        'waterHeaters': [],
        'stairs': [],
        'outdoorSteps': [],
        'drainageZones': [],
        'rainwaterPipes': [],
        'roofSuOverlay': {
            'hasSuModel': None,
            'checkedCategories': [],
            'notApplicable': [],
        },
        'pendingItems': [],
        'paperCollisionCheck': True,
    }
    return {
        'contract': 'plan.review-basis-draft.v1',
        **({'indoorAC': dict(systems=ac_rooms, slots={}, holes=default_holes, frontNormal=None,
                             entranceEvidence='', kdTextHeight=None, outdoorClearanceMM=300,
                             porchForbiddenZones=[],
                             porchReviewRequired=bool(depth_candidates.get('entranceAreas')),
                             furnitureReviewRequired=bool(depth_candidates.get('furnitureBlockCount')))} if ac_rooms else {}),
        'constructionDepth': depth_draft,
        'sourceSHA256': source_sha,
        'openingTextHeightMM': 2.5,
        'requireZeroLayerAccounting': True,
        'allowedLayer0Handles': [],
        'allowedColumnNonNativeHandles': [],
        'layouts': [],
        'layers': [],
        'dimensions': [],
        'axes': [],
        'captions': captions,
        'columns': columns,
        'roofs': [],
        'wallHeights': {
            'floors': [],
            'excludedWalls': [],
        },
        'notes': [],
    }

def build_p0_draft(source_sha, survey_data, summary):
    from p0_holes import _floor
    from p1_kitchens import kitchen_clue
    objects = survey_data['objects']
    depth = summary['constructionDepthCandidates']
    clues = []
    for row in objects:
        clue = kitchen_clue(row)
        if clue:
            kind, point = clue
            clues.append(dict(handle=row['handle'], floor=_floor(row), kind=kind, point=point))
    floors = sorted({_floor(row) or '未标层模型区' for row in objects if row.get('type') == 'TDbWall'})
    unresolved = {
        'openings': {'question':'核对门窗用途、外门类别与逐樘来源。',
                     'handles':[r['handle'] for r in objects if r.get('type') in ('TDbOpening','TDbCornerWin')]},
        'holeRegions': {'question':'逐层确认厨房与卫生间边界、用途、孔型和数量；无厨房或无湿区须有来源。',
                        'floors':floors, 'kitchenClues':clues},
        'datums': {'question':'核实标高测点、楼层及来源。',
                   'handles':[r['handle'] for r in objects if r.get('type')=='TDbSymbElevation']},
        'offsetWallAxes': {'question':'逐墙核定偏心、轴位及控制依据。', 'wallHints':summary['offsetWallHints']},
        'bathroomExhaust': {'question':'逐室核定可用外窗、暗卫或实墙排放。',
                           'rooms':[dict(id=r['id'],floor=r.get('floor'),doors=r.get('doors',[]))
                                    for r in depth['bathrooms']]},
    }
    return dict(draft=True, sourceSHA256=source_sha, openings={'doors':{}}, holeRegions=[],
                datums=[], offsetWallAxes=[], bathroomExhaust=[], pendingDecisions=[], toConfirm=unresolved)
