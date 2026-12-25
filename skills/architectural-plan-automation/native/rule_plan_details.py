"""Project-specific wall control decisions and roof inventory. No geometry writes."""
from math import dist

from plan_depth_titles import _is_roof_title, _sheets_or_paper_has_roof


def title_parts(node):
    if node.get('visibleForPlot') is False:
        return
    if node.get('value'):
        yield str(node['value']).strip()
    for child in node.get('children') or node.get('parts') or ():
        yield from title_parts(child)


def roof_inventory(source, titles):
    """Run before deriving outer stations. Unassigned titles are clues only."""
    sheets = titles.get('sheets') or []
    assigned = {s['titleSourceHandle']:s.get('layout') for s in sheets if s.get('titleSourceHandle')}
    native, candidates = {}, []
    for obj in source:
        if obj.get('type') != 'TDbDrawingName' or not obj.get('handle'):
            continue
        h = obj['handle']
        labels = list(title_parts(obj.get('geometry') or obj))
        native[h] = dict(text=labels, layout=assigned.get(h))
        if any(_is_roof_title(t) for t in labels):
            candidates.append(h)
    return dict(native=native, sourceRoofCandidates=sorted(candidates),
                unresolvedTitles=sorted(set(assigned)-set(native)),
                configuredRoof=_sheets_or_paper_has_roof(sheets),
                layouts=[s.get('layout') for s in sheets],
                note='核对独立屋顶图及楼层附带屋面，未确认外缘不作为檐口测站。')


def frozen_wall_profile(obj):
    from p0_axes import _ends, _widths
    ends = _ends(obj)
    if obj.get('type')!='TDbWall' or not ends:
        return None
    left,right,method = _widths(obj,ends)
    if method!='native':
        return None
    return dict(ends=ends,leftMM=left,rightMM=right)


def retained(source, current):
    """An endpoint reversal also reverses the meaning of native left and right."""
    from p0_axes import TOL_MM
    if not source or not current or len(source['ends'])!=2 or len(current['ends'])!=2:
        return False
    ends = current['ends']
    widths = [current['leftMM'],current['rightMM']]
    for order in (1,-1):
        if (all(dist(p,q)<=TOL_MM for p,q in zip(source['ends'],ends[::order]))
                and all(abs(x-y)<=TOL_MM for x,y in zip(
                    [source['leftMM'],source['rightMM']],widths[::order]))):
            return True
    return False


def physical_bindings(fact, model, source, profile, instances, chains):
    """Resolve frozen grips and the independently registered opposite end of a folded label."""
    from p0_axes import (_normal, _offset, _control_offset, _resolve_geometry,
                         _points_for, TOL_MM)
    from plan_placement import folded_station
    start,end = profile['ends']
    normal = _normal(start,end)
    resolved = _resolve_geometry(fact,model)
    target = _control_offset(fact.get('control'),source,start,normal)
    controls = {}
    line_ids = set()
    for field in ('axisLineHandles','labelHandles','stationRefs'):
        entries = []
        for ref in resolved.get(field,[]):
            if isinstance(ref,str):
                ref = dict(handle=ref)
            h = ref['handle']
            points = _points_for(model.get(h,{}), field, ref)
            delta = [_offset(p,start,normal)-target for p in points]
            if any(abs(error)>TOL_MM for error in delta):
                raise ValueError('成图定位点偏离登记控制轴 '+h)
            entry = dict(handle=h, points=points, errorMM=delta)
            if field=='axisLineHandles':
                line_ids.add(h)
            elif field=='stationRefs':
                chain = chains.get(h,{})
                if chain.get('role')!='axes' or not chain.get('stationMatch'):
                    raise ValueError('缺少已核轴间整链 '+h)
                entry.update(side=chain.get('side'),index=ref['index'])
            entries.append(entry)
        controls[field] = entries

    labels = {}
    for h,r in instances.items():
        if r.get('line') not in line_ids:
            continue
        if abs(_offset(r['anchor'],start,normal)-target)>TOL_MM:
            raise ValueError('轴号接合点偏离控制轴 '+h)
        fold = None
        if r.get('leader'):
            circles = [p for p in model[h].get('parts',[]) if p.get('kind')=='circle' and p.get('visibleForPlot')]
            other = max(r['segment'],key=lambda p:dist(p[:2],r['anchor'][:2]))
            j = int(abs(r['anchor'][1]-other[1])>abs(r['anchor'][0]-other[0]))
            side = (('west','east'),('south','north'))[j][int(r['anchor'][j]>other[j])]
            if len(circles)==1:
                fold = folded_station(model[h],circles[0],side,model.values())
            if not fold or fold['axis']!=r['line'] or fold['tail']!=r['leader']:
                raise ValueError('折轴号未能按实际引线接回控制轴 '+h)
        labels[h] = dict(number=r['label'],anchor=r['anchor'],line=r['line'],fold=fold)
    if (not line_ids or not controls['stationRefs'] or not controls['labelHandles']
            or any(t['handle'] not in labels for t in controls['labelHandles'])
            or len({x['number'] for x in labels.values()})!=1):
        raise ValueError('独立控制轴未取得一致的轴号和测站依据')
    return dict(control=fact['control'], offsetFromBaselineMM=target,
                offsetFromCenterMM=target-(profile['leftMM']-profile['rightMM'])/2,
                registered=controls, labels=labels)


def check_offsets(rows,audit,source,emit):
    from p0_axes import intake_hints, _normal, _coincident_lines, TOL_MM
    from rule_axis_scope import report, wall_sets
    from rule_sheet_evidence import measurement
    facts = getattr(audit,'label_inputs',{}).get('offsetFacts')
    if not facts:
        return
    instances = measurement(rows,'A26','axis-source-occupancy').get('instances',{})
    chains = measurement(rows,'D01','chain-stations')
    lines = [x for x in audit.model.values() if x.get('type')=='AcDbLine' and x.get('layer')=='A-DOTE']
    floors = {h:f for f,hs in wall_sets(audit.b)[0].items() for h in hs}
    issues = [i for i in audit.p0.get('issues',[]) if str(i.get('check','')).startswith('p0-offset-wall-')]
    hints = {x['wallHandle']:x for x in intake_hints(source) if x['wallHandle'] in floors}
    items, axes, unresolved, pending = {}, {}, [], []
    major = measurement(rows,'A01','major-wall-axis')
    profiles = {k:frozen_wall_profile(source[k]) for k in major if k in source}
    for h in hints:
        matched = [x for x in facts if x.get('wallHandle')==h]
        if len(matched)!=1 or not matched[0].get('basis'):
            unresolved.append(h)
            continue
        fact = matched[0]
        before = frozen_wall_profile(source[h])
        after = frozen_wall_profile(audit.model.get(fact.get('modelWallHandle') or h,{}))
        item = dict(floor=floors[h],use=fact.get('use'),basis=fact['basis'],
                    source=before,reopened=after,profileKept=retained(before,after))
        items[h] = item
        if not item['profileKept'] or fact.get('sourceToModel'):
            unresolved.append(h)
            continue
        ends = after['ends']
        item['joinedControls'] = {}
        for k,p in profiles.items():
            if k==h or not p or floors.get(k)!=floors[h]:
                continue
            joints = [pt for pt in ends if any(dist(pt,x)<=TOL_MM for x in p['ends'])]
            if joints:
                same = retained(p,frozen_wall_profile(audit.model.get(k,{})))
                item['joinedControls'][k] = dict(joints=joints,lengthMM=dist(*p['ends']),
                                                  retained=same,coverage=major[k])
                if not same or major[k].get('uncovered') or not major[k].get('axisHandles'):
                    unresolved.append(k)
        parallels = sorted(_coincident_lines(lines,ends,_normal(*ends),after['leftMM'],after['rightMM']))
        item['parallelLines'] = parallels
        if fact.get('use')=='no-axis':
            if parallels:
                unresolved.append(h)
            continue
        if fact.get('use')!='independent' or (fact.get('control') or {}).get('type')!='registered-wall':
            unresolved.append(h)
            continue
        axes[h] = dict(floor=floors[h],basis=fact['basis'])
        try:
            bound = physical_bindings(fact,audit.model,source,after,instances,chains)
            control = fact['control']['sourceHandle']
            if not retained(frozen_wall_profile(source[control]),frozen_wall_profile(audit.model.get(control,{}))):
                raise ValueError('控制墙重开位置或左右宽待复核')
            if control==h or floors.get(control)!=floors[h]:
                raise ValueError('本项只核本层独立控制墙，其他依据另核')
            if set(parallels)!={r['handle'] for r in bound['registered']['axisLineHandles']}:
                raise ValueError('贯穿偏墙的实际轴线与登记不符')
            axes[h].update(bound)
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            pending.append(h)
            axes[h]['needs'] = str(exc)
    if issues:
        unresolved.extend(str(i.get('object')) for i in issues)
    if items and 'A08' in rows:
        report(rows,emit,'A08','wall-role-evidence',dict(walls=items,p0Issues=issues),
               set(items)|set(unresolved),[],unresolved+pending,
               '按项目逐墙登记核偏墙定位用途、原生左右宽、平行轴线和端点相接主墙的实际覆盖。数值精度只用于读回，未设短墙或共线归并阈值。')
    if axes and 'A15' in rows:
        report(rows,emit,'A15','independent-offset-control',axes,axes,[],
               pending+[h for h in unresolved if h in axes]+[str(i.get('object')) for i in issues],
               '按实有偏墙和已登记控制墙复核轴位、已读轴号引线及真实轴间测站。未验证门廊柱归并、其他偏心设计或改轴。')


def compare_floors(shapes, controls):
    """Use a supported translation only. Exposed footprints are candidates, not roof edges."""
    from shapely.affinity import translate
    from rule_axis_scope import noncollinear
    from rule_sheet_evidence import coincident_faces
    plates, pairs, missing = {}, [], []
    for floor,c in controls.items():
        mat = c.get('transform') or []
        if (floor not in shapes or not str(floor).isdigit() or len(mat)!=6
                or list(mat[:4])!=[1,0,0,1]
                or not noncollinear([v['common'] for v in c.get('anchors',[]) if v.get('common')])):
            missing.append(str(floor))
            continue
        before, after = shapes[floor]
        if not coincident_faces(before['face'],after['face']):
            missing.append(str(floor))
            continue
        plates[int(floor)] = translate(after['face'],*mat[4:])
    for k,lower in sorted(plates.items()):
        upper = plates.get(k+1)
        if upper is None:
            continue
        exposed = lower.difference(upper)
        pairs.append(dict(lower=str(k), upper=str(k+1),
                          lowerOutsideUpperM2=exposed.area/1e6,
                          upperOutsideLowerM2=upper.difference(lower).area/1e6,
                          exposedCandidate=exposed.wkt if not exposed.is_empty else None))
    return pairs, missing


def check_project_details(rows,audit,source,shapes,emit):
    from rule_axis_scope import report
    from rule_observations import values
    from rule_sheet_evidence import measurement
    check_offsets(rows,audit,source,emit)
    depth = audit.b.get('constructionDepth') or {}
    titles = depth.get('titleAndArea') or {}
    sheets = titles.get('sheets') or []
    if not sheets or 'A29' not in rows:
        return
    scan = roof_inventory(source.values(),titles)
    paper = getattr(audit,'paper',None) or {}
    scan['paperRoof'] = _sheets_or_paper_has_roof([],paper)
    reopened=roof_inventory(audit.model.values(),titles)
    scan['reopenedRoofCandidates']=reopened['sourceRoofCandidates']
    scan['lostRoofCandidates']=sorted(set(scan['sourceRoofCandidates'])-set(scan['reopenedRoofCandidates']))
    pending = list(scan['unresolvedTitles'])+list(scan['reopenedRoofCandidates'])
    scope = {}
    for sheet in sheets:
        layout = sheet.get('layout') or '?'
        h = sheet.get('titleSourceHandle')
        wanted = sheet.get('drawingTitle')
        original = scan['native'].get(h,{}).get('text',[])
        from native_title import inserted_title
        actual = list(values(inserted_title(sheet,audit.model.values()) or {})) if h else []
        ok = bool(wanted and wanted in original and wanted in actual and layout in paper
                  and layout in getattr(audit,'ink',{}).get('checkedLayouts',[])
                  and sum(s.get('layout')==layout for s in sheets)==1
                  and sum(s.get('titleSourceHandle')==h for s in sheets)==1)
        plotted=[t for t in (paper.get(layout) or {}).get('texts',[])
                 if t.get('type')=='TDbDrawingName' and t.get('visibleForPlot',True)
                 and wanted in (t.get('texts') or [])]
        ok=ok and len(plotted)==1
        scope[layout] = dict(handle=h,expected=wanted,source=original,reopened=actual,
                             paperTitles=[t.get('handle') for t in plotted],
                             bound=ok,roofTitle=any(_is_roof_title(x) for x in actual))
        if not ok:
            pending.append(layout)
    reasons = [i for i in depth.get('pendingItems',[]) if isinstance(i,dict)
               and any(w in str(i) for w in ('屋顶','屋面','檐口'))]
    if (scan['configuredRoof'] or scan['paperRoof'] or scan['sourceRoofCandidates']
            or any(r['roofTitle'] for r in scope.values())):
        pending.extend(scan['sourceRoofCandidates'] or ['屋顶图幅及边段归属'])
    if reasons:
        pending.extend(i.get('code') or '屋面依据' for i in reasons)
    elif not pending:
        pending.append('独立屋顶图及附带屋面的任务范围')
    registration = measurement(rows,'A27','registered-axis-numbers')
    controls = registration.get('controls') or {}
    pairs = []
    if controls and rows['A27']['status']=='partial':
        pairs,missing = compare_floors(shapes,controls)
        pending.extend(missing)
    if len(pairs)!=len(sheets)-1 or len(controls)!=len(sheets):
        pending.append('相邻层配准依据')
    for pair in pairs:
        if pair.get('exposedCandidate'):
            pending.append(str(pair['lower'])+'层退让区归属')
    result = dict(inventory=scan,sheets=scope,projectItems=reasons,
                  drainageBasis=depth.get('noDrainageBasis'),extraRoofTaskInferred=False,
                  registrationMode=registration.get('mode'),referenceFloor=registration.get('referenceFloor'),
                  controls=controls,footprints=pairs,adoptedRoofEdges=[])
    report(rows,emit,'A29','roof-inventory-and-overlap',result,scope,[],pending,
           '核对原生图名、已配图幅和重开记录，按共同墙端点平移叠合外墙本体。轮廓差仅供筛查，屋面边段及排水依据待核，未增画或采用檐口测站。')
