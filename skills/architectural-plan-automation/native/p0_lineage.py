"""Source identity, destructive operations and independent model-space accounting."""
import json
import math
import hashlib
from pathlib import Path
from plan_runtime_identity import read, digest, write_new

def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest().upper()

def index(rows):
    out = {}
    for row in rows:
        h = str(row.get('handle') or '').upper()
        if not h or h in out:
            raise ValueError('原图/成图句柄缺失或重复 '+h)
        out[h] = row
    return out

def inventory(rows):
    return fingerprint({h:r['type'] for h,r in index(rows).items()})

def requested(record):
    if record.get('legacySheetItems') or any(isinstance(x,dict) and x.get('layer')=='参考-旧图签附注' for x in record.get('layers') or ()):
        return True
    if record.get('furnitureEndTrims') or any(isinstance(item,dict) and 'endTrim' in item for item in record.get('layers') or ()):
        return True
    # Legacy plans never supplied a root inventory or its per-object decisions.
    return any(k in record for k in ('sourceGuard', 'rootSourceSHA256', 'sourceChanges',
                                     'referenceAreas'))


def register(source, survey):
    receipt=Path(survey).parent/'receipt.json'
    rec=read(receipt)
    if (rec.get('mode')!='survey' or rec.get('products',{}).get('survey.json')!=digest(survey)
        or rec.get('sourceSHA256')!=digest(source)):
        raise ValueError('根图原生测读凭据不匹配')
    return dict(rootSourceSHA256=digest(source), surveySHA256=digest(survey),
                ruleSHA256=digest(Path(__file__).resolve().parents[1]/'assets/release-locks/default.json'),
                surveyReceiptSHA256=digest(receipt),
                inventorySHA256=inventory(read(survey)['objects']))

def operations(plan):
    for x in plan.get('rooms') or []:
        if x.get('h'):
            yield x['h'],'room',None
    for x in plan.get('retire') or []:
        yield x['h'], 'retire', x['type']
    for x in plan.get('multiFlights') or []:
        for h in x.get('originalLines') or []:
            yield h, 'stairs', None
    for x in plan.get('columnReplacements') or []:
        if x.get('handle') and x.get('retireSource') is not False:
            yield x['handle'], 'column', None
    for h in plan.get('openingDeletes') or []:
        yield h, 'opening', 'TDbOpening'

def nonempty(v):
    return isinstance(v,str) and bool(v.strip()) and v.strip() not in ('待核','待确认','未知','无','-')

def authorize(plan, rows, changes, floors):
    src = index(rows)
    approved = index(changes)
    seen = set()
    for h,op,kind in operations(plan):
        h = h.upper()
        r = src.get(h,{})
        a = approved.get(h,{})
        if h in seen or a.get('operation') != op or (kind and kind != r.get('type')):
            raise ValueError('重复或未授权删除 '+h)
        seen.add(h)
    for h,a in approved.items():
        r = src.get(h,{})
        op = a.get('operation')
        t = r.get('type')
        if (not t or t != a.get('type') or not a.get('floor') or
            any(not nonempty(a.get(k)) for k in ('reason','evidence','purpose')) or
            a.get('approved') is not True):
            raise ValueError('缺少逐件类型、楼层、用途或签认 '+h)
        from plan_spec_assembler import _in_floor_spec
        if not any(str(f['floor']) == str(a['floor']) and
                   _in_floor_spec(r,f,single_floor=len(floors)==1) for f in floors):
            raise ValueError('授权与冻结楼层不符 '+h)
        if op == 'modify':
            if not a.get('expected') or not set(a['expected']) <= set(FIELDS):
                raise ValueError('修改须逐字段登记目标 '+h)
            continue
        if h not in seen:
            raise ValueError('授权无对应作业 '+h)
        if op=='room':
            if t not in ('AcDbText','TDbText','AcDbMText','AcDbBlockReference') or a['purpose']!='roomName':
                raise ValueError('房名替换来源不符 '+h)
            job=next(r for r in plan['rooms'] if str(r.get('h')).upper()==h)
            if a.get('name')!=job['name'] or a.get('center')!=job['center']:
                raise ValueError('房名替换位置与装配不符 '+h)
        elif op == 'retire':
            if not cleanable(t,a['purpose'],r.get('layer','')):
                raise ValueError('禁止通用清理主体、未知线条与图名 '+h)
        elif op in ('stairs','column'):
            if t not in ('AcDbLine','AcDbPolyline','AcDbBlockReference') or not a.get('group'):
                raise ValueError('替换须核原件类别与组 '+h)
            if op == 'stairs' and (a['purpose']!='stairOutline' or t=='AcDbBlockReference'):
                raise ValueError('楼梯原线来源错误 '+h)
            if op == 'column' and a['purpose']!='columnOutline':
                raise ValueError('柱源用途错误 '+h)
        elif op != 'opening' or a['purpose'] != 'openingRevision':
            raise ValueError('禁止未知操作 '+h)

def cleanable(t,p,layer):
    return ((p=='oldDimension' and t in ('TDbDimension2','AcDbAlignedDimension','AcDbRotatedDimension'))
         or (p=='roomArea' and t in ('AcDbText','AcDbMText','TDbText') and '面积' in layer)
         or (p=='frame' and t in ('AcDbLine','AcDbPolyline','AcDbBlockReference') and layer in ('A-图框','图框','TITLE'))
         or (p=='fill' and t=='AcDbHatch' and layer in ('A-填充','填充','HATCH')))

FIELDS = ('vertices','closed','a','b','center','radius','blockName','blockPosition',
          'blockRotation','blockScale','wallStart','wallEnd','wallLeft','wallRight',
          'wallBase','wallHeight','columnWidth','columnDeep','columnHeight','openingWidth','openingHeight','openingWinSill','openingDoorSill','bounds','grips','position','text','value','layer')

def close(x,y,tol):
    if isinstance(x,(tuple,list)) and isinstance(y,(tuple,list)):
        return len(x)==len(y) and all(close(a,b,tol) for a,b in zip(x,y))
    if type(x) in (int,float) and type(y) in (int,float):
        return math.isclose(x,y,abs_tol=tol,rel_tol=0)
    return x==y

def caption_grip(original, current, number, tol):
    """Only a first native caption may add its own grip; all existing points stay fixed."""
    if not number or original.get('type')!='TDbOpening' or current.get('type')!='TDbOpening':
        return False
    pre=original.get('grips') or []
    post=current.get('grips') or []
    if len(pre)!=4 or len(post)!=5 or not close(pre,post[:4],tol):
        return False
    def visible(r):
        return [t for t in r.get('parts',[]) if t.get('kind')=='text' and t.get('visibleForPlot') is not False and t.get('value')]
    parts=visible(current)
    if visible(original) or len(parts)!=1 or parts[0]['value']!=number:
        return False
    t=parts[0]
    if t.get('style')!='_TCH_WINDOW' or not t.get('bounds') or len(post[-1])<2:
        return False
    from shapely.geometry import Point, Polygon, box
    poly=Polygon(t['corners']) if len(t.get('corners',[]))==4 else box(*t['bounds'][0][:2],*t['bounds'][1][:2])
    return poly.is_valid and poly.area>0 and poly.distance(Point(post[-1][:2]))<=tol

def component_footprint(row):
    from shapely.geometry import box
    a,b=row['bounds']
    base=box(*a[:2],*b[:2])
    if row['type']!='TDbMultiStair':
        return base
    # The native extents may omit the landing. Use only continuous, visible tread geometry.
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    lines=[LineString([q['a'][:2],q['b'][:2]]) for q in row.get('parts',[])
           if q.get('kind')=='line' and q.get('visibleForPlot') is not False and q.get('a') and q.get('b')]
    return unary_union([base,*lines])

def _paired_treads(src, dst, changes, guard):
    """First-storey cut plan: demand the exact same old tread and a visible upper counterpart."""
    pair=guard.get('pairedStair')
    if not pair:
        return {}
    from p0_axes import _registration, _mapped
    from shapely.geometry import LineString, box
    floors=pair['floors']
    groups=pair['groups']
    maps=[]
    anchors=[]
    for floor in floors:
        xf,points=_registration(pair['registration'][floor],dst,set())
        maps.append(xf)
        anchors.append(points)
    if set(anchors[0])!=set(anchors[1]) or any(math.dist(p,anchors[1][h])>1 for h,p in anchors[0].items()):
        raise ValueError('楼梯上下层配准不能复现')
    def key(a,b,i):
        return tuple(sorted(tuple(round(v,2) for v in _mapped(q[:2],maps[i])) for q in (a,b)))
    originals=[]
    native=[]
    for i,(floor,group) in enumerate(zip(floors,groups)):
        lines={}
        for h,rec in changes.items():
            if (rec.get('operation')!='stairs' or rec.get('group')!=group or str(rec['floor'])!=floor
                    or h in dst or h not in src or src[h].get('closed')):
                continue
            ends=src[h].get('vertices') or []
            if len(ends)==2:
                lines.setdefault(key(*ends,i),[]).append(h)
        originals.append(lines)
        matches=[]
        for h,row in dst.items():
            if h in src or row['type']!='TDbMultiStair' or row.get('visibleForPlot') is False:
                continue
            parts=[x for x in row.get('parts',[]) if x.get('visibleForPlot') is not False]
            if not any(x.get('value')==('上','下')[i] for x in parts):
                continue
            visible={key(x['a'],x['b'],i) for x in parts if x.get('kind')=='line' and x.get('a') and x.get('b')}
            if len(visible.intersection(lines))>=3:
                matches.append((h,visible))
        if len(matches)!=1:
            return {}
        native.append(matches[0])
    (lower,below),(upper,above)=native
    if lower==upper or len(below & above & originals[0].keys() & originals[1].keys())<3:
        return {}
    proof={}
    for segment in above & originals[0].keys() & originals[1].keys():
        if len(originals[0][segment])!=1 or len(originals[1][segment])!=1:
            continue
        if abs(math.dist(*segment)-pair['width'])>.05:
            continue
        h=originals[0][segment][0]
        proof[h]=dict(lower=lower,upper=upper,upperOriginal=originals[1][segment][0],commonSegment=segment)
    # A cut landing can appear as adjoining native flight edges on the upper
    # plan. Both old floors must contain that exact edge. Demand end-to-end
    # geometry and two full flight widths, never a bounding rectangle.
    for segment in originals[0].keys() & originals[1].keys():
        if len(originals[0][segment])!=1 or len(originals[1][segment])!=1:
            continue
        a,b = segment
        if math.dist(a,b) <= 2*pair['width']:
            continue
        if a[0]!=b[0] and a[1]!=b[1]:
            continue
        i = 0 if a[1]==b[1] else 1
        pieces = sorted((p,q) for p,q in above if p[1-i] == q[1-i] == a[1-i]
                        and a[i] <= p[i] < q[i] <= b[i])
        if (len(pieces)<3 or pieces[0][0]!=a or pieces[-1][1]!=b or
                any(m[1]!=n[0] for m,n in zip(pieces,pieces[1:])) or
                any(abs(math.dist(*edge)-pair['width'])>.05 for edge in (pieces[0],pieces[-1]))):
            continue
        # Both outer endpoints must meet the two native parallel flight sides.
        if not all(any(pt in edge and edge[0][i]==edge[1][i] and math.dist(*edge)>=pair['width']
                       for edge in above) for pt in (a,b)):
            continue
        proof[originals[0][segment][0]]=dict(lower=lower,upper=upper,
            upperOriginal=originals[1][segment][0],commonSegment=segment,landingEdges=pieces)
    return proof


def reconcile(original, reopened, guard):
    src, dst = index(original), index(reopened)
    if not src or inventory(original)!=guard['inventorySHA256']:
        raise ValueError('独立重开与根图清单不一致')
    changes = index(guard.get('changes',[]))
    compact={x['drop']:x for x in guard.get('coincidentLines',[])}
    issues, ledger, assigned = [], {}, {}
    paired=_paired_treads(src,dst,changes,guard)
    def fail(h,msg):
        issues.append(dict(check='p0-source-accounting',object=h,detail=msg))
    from shapely.geometry import box
    scale = guard.get('mmPerUnit',1)
    import plan_detail_checks
    details=guard.get('details',{})
    target_layers=details.get('layers',{})
    families={r['effectiveBlockName'] for h,r in src.items() if h in target_layers and
              r.get('isDynamicBlock') and r.get('effectiveBlockName')}
    for h,row in src.items():
        if h in target_layers or row.get('effectiveBlockName') not in families:
            continue
        view=dst.get(h,{})
        if any(not plan_detail_checks.same_geometry(row.get(k),view.get(k)) for k in (
                'isDynamicBlock','effectiveBlockName','authoringHandle','dynamicParameters',
                'geometry','layer','aci','blockName')):
            fail(h,'图外或未授权的共享动态家具实例已变化')
    plan_detail_checks.check_callouts(details.get('callouts',[]),dst,scale,fail)
    for h,r in src.items():
        d = dst.get(h)
        a = changes.get(h,{})
        op = a.get('operation','keep')
        ledger[h] = dict(operation=op,type=r['type'])
        if h in compact and not d and op=='keep':
            from source_edge_check import check_survivor
            p=compact[h]
            if not check_survivor(p,src,dst):
                fail(h,'整段去重后同层保留边未完整覆盖原线')
            else:
                ledger[h].update(operation='coincident-line',replacements=[p['keep']])
            continue
        if op=='room':
            names=[]
            for k,v in dst.items():
                if k in src or v['type']!='TDbText' or v.get('visibleForPlot') is False or not v.get('bounds'):
                    continue
                value=''.join(t.get('value','') for t in v.get('parts',[]) if t.get('kind')=='text' and t.get('visibleForPlot') is not False)
                centre=[(x+y)/2 for x,y in zip(*v['bounds'])]
                if ''.join(value.split())==''.join(a['name'].split()) and math.dist(centre[:2],a['center'][:2])*scale<=2:
                    names.append(k)
            if d or len(names)!=1 or names[0] in assigned:
                fail(h,'房名未在批准位置唯一替换')
            else:
                assigned[names[0]]=h
                ledger[h]['replacements']=names
            continue
        if op in ('stairs','column','retire','opening'):
            if d is not None:
                fail(h,'登记退场但原件仍在')
            if op in ('stairs','column'):
                t = 'TDbColumn' if op=='column' else 'TDbMultiStair'
                footprint=component_footprint
                from shapely.ops import unary_union
                matches = [k for k,v in dst.items() if k not in src and v['type']==t
                    and v.get('visibleForPlot') is not False and v.get('bounds') and r.get('bounds')
                    and footprint(v).buffer(2/scale).intersects(footprint(r))]
                cover=unary_union([footprint(dst[k]) for k in matches]).buffer(2/scale)
                witness=paired.get(h) if op=='stairs' else None
                covered=cover.covers(footprint(r))
                if not covered and witness and matches==[witness['lower']]:
                    ledger[h]['upperProjection']=witness
                    covered=True
                if (not matches or not covered or
                    any(assigned.get(k,a['group'])!=a['group'] for k in matches)):
                    fail(h,'未找到同组覆盖原位的真实新构件')
                for k in matches:
                    assigned[k]=a['group']
                ledger[h]['replacements']=matches
            continue
        if not d or r['type']!=d['type'] or (r.get('visibleForPlot',True) and not d.get('visibleForPlot',True)):
            fail(h,'未登记缺失、换型或隐藏')
            continue
        target = guard.get('nativeTitles',{}).get(h)
        if target:
            from native_title import model_matches
            ledger[h]['operation']='nativeTitleEdit'
            if r['type']!='TDbDrawingName' or not model_matches(d,target):
                fail(h,'指定天正图名未原位改写或与冻结字高、名称、比例、位置不符')
            continue
        expected = dict(a.get('expected',{}))
        plan_detail_checks.audit(h,r,d,details.get('layers',{}).get(h),expected,fail)
        if h in guard.get('layers', {}):
            expected['layer'] = guard['layers'][h]
        if h in guard.get('referenceHandles', []):
            expected['layer'] = r.get('layer')
        if r['type'] in ('TDbDrawingName','TDbText','AcDbText','AcDbMText'):
            def values(v):
                return [p['value'] for p in v.get('parts',[]) if p.get('value') and p.get('visibleForPlot') is not False]
            if values(r)!=values(d):
                fail(h,'原生可见文字内容变化')
        keys = set(expected) | (set(r)&set(FIELDS)-{'bounds','grips','layer'})
        if h in guard.get('plainNotes',[]):
            if (r['type']!='AcDbMText' or r.get('layer')!='PUB_TEXT' or not r.get('textInsertion')
                    or not close(r['textInsertion'],d.get('textInsertion'),.1/scale) or op!='keep'
                    or not values(r) or not values(d)):
                fail(h,'原注文字插入点或原位登记不符')
            keys.add('textInsertion')
            ledger[h]['operation']='plain-note-style'
        if not keys.intersection(('textInsertion','vertices','a','blockPosition','wallStart','position','center')):
            if not r.get('grips') and not r.get('bounds'):
                fail(h,'缺少可复核的几何读回')
            keys.add('grips' if r.get('grips') else 'bounds')
        if h in guard.get('wallHeights',{}):
            expected = dict(expected,wallHeight=guard['wallHeights'][h])
        keys.update(expected)
        for key in sorted(keys):
            tol = 1e-7 if key in ('blockScale','blockRotation') else 0.1/scale
            if (key=='grips' and key not in expected and caption_grip(r,d,guard.get('firstCaptions',{}).get(h),tol)):
                ledger[h]['captionGrip']=d[key][-1]
                continue
            if not close(expected.get(key,r.get(key)),d.get(key),tol):
                fail(h,'未经登记或未按批准值修改 '+key)
    if guard.get('elevationTextMoves'):
        from guarded_elevation_text import check_protected
        jobs=guard['elevationTextMoves']
        failures=check_protected(jobs,src,dst)
        issues.extend(failures)
        for job in jobs:
            h=job['handle']
            if h in ledger:
                ledger[h]['elevationTextCheck']=dict(value=job['value'],original=job['from'],
                    target=changes[h]['expected']['grips'][3],observed=(dst.get(h,{}).get('grips') or [None])[-1],
                    verified=not any(i.get('object')==h for i in issues))
    created={h:dst[h]['type'] for h in sorted(dst.keys()-src.keys())}
    return dict(verified=not issues,issues=issues,ledger=ledger,created=created)

def audit_candidate(initial,source,binding,folder,directory,model_rows):
    guard=trace(initial,source,binding,folder)
    original=[json.loads(line) for line in (directory/'p0-original'/'model.jsonl').read_text('utf-8-sig').splitlines() if line.strip()]
    return reconcile(original,model_rows,guard)


def inside_reference(row,areas):
    bounds=row.get('bounds')
    if not bounds or row.get('type') in ('TDbWall','TDbColumn','TDbOpening','TDbDrawingName','TDbMultiStair'):
        return False
    return any(area.get('evidence') and all(area['bounds'][0][i]<=pt[i]<=area['bounds'][1][i]
        for i in (0,1) for pt in bounds) for area in areas)

def business_rows(rows,guard):
    # Never filter the original inventory, the deletion ledger or plotted geometry.
    refs=set(guard.get('referenceHandles',[]))
    areas=guard.get('referenceAreas',[])
    return [r for r in rows if str(r.get('handle')).upper() not in refs or not inside_reference(r,areas)]

def floor_of(row,floors):
    from plan_spec_assembler import _in_floor_spec
    match=[str(f['floor']) for f in floors if _in_floor_spec(row,f,single_floor=len(floors)==1)]
    if len(match)!=1:
        raise ValueError('楼层范围缺失或重复 '+row['handle'])
    return match[0]

def freeze(source,survey,intake,dec,plan,basis,p0):
    root = register(source,survey)
    if read(intake/'root-source.json')!=root or dec.get('rootSourceSHA256')!=root['rootSourceSHA256']:
        raise ValueError('原始输入登记与项目决策不符，禁止重绑清洗副本')
    for k in ('retire','openingDeletes','multiFlights','layers'):
        if k in dec:
            plan[k]=__import__('copy').deepcopy(dec[k])
    rows = read(survey)['objects']
    if not rows:
        raise ValueError('缺少可核原始对象清单')
    changes = list(dec.get('sourceChanges',[]))
    archived={v['h'] for v in plan.get('layers',[]) if v.get('layer')=='参考-旧图签附注'}
    if archived:
        if any(r.get('layer')=='参考-旧图签附注' for r in rows):
            raise ValueError('旧图签图层已被占用')
        listed=index(dec.get('legacySheetItems',[]))
        if archived!=set(listed):
            raise ValueError('旧图签须逐个登记')
        for h in archived:
            src=index(rows)[h]
            approval=listed[h]
            if not approval.get('evidence') or src.get('type')!=approval.get('type') or not src.get('bounds'):
                raise ValueError('旧图签缺范围与依据 '+h)
            if src['type']=='AcDbBlockReference':
                if src.get('blockName')!=approval.get('name') or src['bounds'][1][0]-src['bounds'][0][0]<10000:
                    raise ValueError('原图框块名或范围不符 '+h)
            elif src['type'] in ('AcDbText','TDbText'):
                if not any(w in src.get('layer','') for w in ('核对说明','PUB_TEXT')):
                    raise ValueError('非图框附注 '+h)
            else:raise ValueError('不允许在视口隐藏主体构件 '+h)
        from plan_intake_drafts import _EXTRA_LAYER_SPECS
        reference_layer=next(x for x in _EXTRA_LAYER_SPECS if x['name']=='参考-原图框')
        if not any(x['name']=='参考-旧图签附注' for x in plan.get('layerSpecs',[])):
            plan.setdefault('layerSpecs',[]).append(dict(reference_layer,name='参考-旧图签附注'))
    source_index=index(rows)
    for room in dec.get('rooms') or []:
        if not room.get('h') or str(room['h']).upper() in index(changes):
            continue
        h=room['h'].upper()
        row=source_index[h]
        changes.append(dict(handle=h,type=row['type'],operation='room',purpose='roomName',
            floor=floor_of(row,dec['floors']),reason='核定房名原生转换',evidence='project-decisions.rooms '+h,
            approved=True,name=room['name'],center=room['center']))
    floors = dec.get('floors',[])
    from plan_spec_assembler import _in_floor_spec
    # Roof plans without storey walls may carry superseded native dimensions.
    extra=dec.get('roofDimensionScope')
    if extra:
        if not extra.get('evidence') or not extra.get('bounds') or not any(
              r['type']=='TDbSlopeRoof' and _in_floor_spec(r,extra,single_floor=False) for r in rows):
            raise ValueError('屋顶尺寸范围无原生坡屋面依据')
        if any(str(a['floor'])==str(extra['floor']) and a.get('purpose')!='oldDimension' for a in changes):
            raise ValueError('屋面附加范围仅用于原尺寸')
    authorize(plan,rows,changes,floors+([extra] if extra else []))
    from plan_spec_assembler import _in_floor_spec
    reference=set()
    for area in dec.get('referenceAreas',[]):
        bounds = area.get('bounds')
        if (not isinstance(bounds,list) or len(bounds)!=2 or
                any(len(pt)<2 or not all(math.isfinite(v) for v in pt[:2]) for pt in bounds) or
                any(bounds[1][i]<=bounds[0][i] for i in (0,1))):
            raise ValueError('参考区边界无效')
        if not nonempty(area.get('evidence')) or not area.get('bounds'):
            raise ValueError('参考区必须有边界与依据')
        for row in rows:
            ext = row.get('bounds')
            overlaps = ext and all(ext[0][i] <= bounds[1][i] and ext[1][i] >= bounds[0][i] for i in (0,1))
            if overlaps or _in_floor_spec(row,{'bounds':bounds},single_floor=False):
                if row['type'] in ('TDbWall','TDbColumn','TDbOpening','TDbDrawingName') or any(
                       _in_floor_spec(row,f,single_floor=False) for f in floors):
                    raise ValueError('参考范围侵入主体或原生构件 '+row['handle'])
                if not inside_reference(row,[area]):
                    raise ValueError('参考区未完整覆盖原对象 '+row['handle'])
                reference.add(row['handle'].upper())
    if any(a['handle'].upper() in reference for a in changes):
        raise ValueError('排除的参考对象须留在原位')
    from rule_operations import stage_actions
    exclusions=stage_actions(plan,basis,source_index)
    layers = {x['h'].upper():x['layer'] for x in plan.get('layers', [])}
    if reference.intersection(layers):
        raise ValueError('参考对象不可改层')
    from p0_drainage import prepare,bind_inventory
    depth=basis.setdefault('constructionDepth',{})
    depth['mmPerUnit']=float(dec.get('mmPerUnit',1))
    depth['referenceHandles']=sorted(reference)
    for z in depth.get('drainageInventory',[]):
        if z.get('handle') in reference and z.get('action')!='exclude':
            raise ValueError('参考区不得作为本项目汇水区')
    depth.setdefault('drainageInventory',[])
    from stair_clearance import bind
    bind(depth,rows,plan)
    from native_title import bind_titles,uses_native_group
    sheets=[x for x in (depth.get('titleAndArea') or {}).get('sheets',[]) if x.get('titleSourceHandle') or uses_native_group(x)]
    titles=bind_titles(dict(depth,titleAndArea=dict(sheets=sheets)),rows,changes) if sheets else {}
    for sheet in sheets:
        sheet.setdefault('areaSourceHandle','')
    bind_inventory(rows,dec,depth)
    prepare(depth)
    from p0_equipment import bind_rooms
    rooms=bind_rooms(rows,dec,basis)
    scale=float(dec.get('mmPerUnit',1))
    if not math.isfinite(scale) or scale<=0:
        raise ValueError('单位无效')
    guard = dict(root, layers=layers, rooms=rooms, referenceHandles=sorted(reference), decisionsSHA256=fingerprint(dec), changes=changes,
                 mmPerUnit=scale, floors=floors+([extra] if extra else []), wallHeights={h.upper():f['height'] for f in plan['walls'] for h in f['handles']})
    if scale==1:
        from source_edge_check import stair_pairs,jamb_targets
        original=index(rows)
        if basis.get('axes') and guard['floors']:
            from rule_axis_scope import freeze_scope
            guard['axisScope']=freeze_scope(original,guard,basis,dec.get('offsetAxisStoreys'))
        candidates=stair_pairs(original,plan.get('layers',[]),reference|set(index(changes)),floors)
        if candidates:
            plan['coincidentLines']=guard['coincidentLines']=candidates
        guard['jambTargets']=jamb_targets(original,plan,dec)
        # Only source notes inside the actual project, never retired or translated references.
        import re as _note_re
        notes=[h for h,r in original.items() if h not in reference and h not in index(changes)
               and r.get('layer')=='PUB_TEXT' and r.get('type')=='AcDbMText'
               and (g:=r.get('geometry',{})).get('visibleForPlot') and g.get('style')=='Standard'
               and _note_re.fullmatch(r'[\u4e00-\u9fff]{1,6}',g.get('value') or '')
               and r.get('bounds') and r['bounds'][1][0]-r['bounds'][0][0]>=len(g['value'])*300]
        if notes:plan['plainNotes']=guard['plainNotes']=notes
    for doc in (plan,basis,p0):
        doc['rootSourceSHA256']=root['rootSourceSHA256']
    if dec.get('pairedStair'):
        pair=dec['pairedStair']
        groups=pair['groups']
        floors=[str(f) for f in pair['floors']]
        if (len(set(groups))!=2 or len(groups)!=2 or len(floors)!=2 or int(floors[1])!=int(floors[0])+1):
            raise ValueError('上下层楼梯必须由两个不同组、相邻楼层组成')
        flights=[x for key in groups for x in plan['multiFlights'] if x['key']==key]
        if ([s['floorMode'] for s in flights]!=[0,2] or
                any(flights[0][f]!=flights[1][f] for f in ('width','pitch','count','height','baselineSide'))):
            raise ValueError('首层与顶层楼梯参数不一致')
        from p0_axes import _mapped
        paths=[[_mapped(pt,dec['offsetAxisStoreys'][floor]['toCommon']) for pt in flight['path']]
               for flight,floor in zip(flights,floors)]
        if len(paths[0])!=len(paths[1]) or any(math.dist(x,y)>.05 for x,y in zip(*paths)):
            raise ValueError('楼梯路径跨层不一致')
        guard['pairedStair']=dict(groups=groups,floors=floors,width=flights[0]['width'],registration=dec['offsetAxisStoreys'])
    guard['firstCaptions']={q['handle']:q['number'] for q in plan.get('captions',[])
        if q.get('newNumber') and not q.get('sourceNumber') and q.get('number')}
    import plan_detail_checks
    detail_dec=dict(dec,kitchenBathHoles=depth.get('kitchenBathHoles',dec.get('kitchenBathHoles')))
    if sheets:
        guard['nativeTitles']=titles
    guard['details']=plan_detail_checks.bind(detail_dec,plan,rows,root['rootSourceSHA256'],scale)
    if exclusions:
        guard['furnitureExclusions']=exclusions
    if dec.get('pendingDecisions'):
        guard['openDecisions']=[dict(object=i['object'],question=i['question'])
                                for i in dec['pendingDecisions'] if isinstance(i,dict)
                                and i.get('object') and i.get('question')]
    guard['referenceAreas']=dec.get('referenceAreas',[])
    plan['sourceChanges']=changes
    from guarded_elevation_text import approved_moves
    moves=approved_moves(rows,guard)
    if any(d.get('elevationTextMoves',moves)!=moves for d in (plan,basis)):
        raise ValueError('禁止在根图逐件签认以外追加移字')
    if moves:
        from copy import deepcopy
        for d in (plan,basis,guard):
            d['elevationTextMoves']=deepcopy(moves)
    basis['sourceGuard']=guard
    p0['guardSHA256']=fingerprint(guard)
    return guard

def check_bundle(source,basis_path,folder,plan_path=None):
    folder=Path(folder)
    if not (folder/'assembly-receipt.json').is_file():
        raise ValueError('缺装配回执，禁止外部计划直写')
    rec=read(folder/'assembly-receipt.json')
    basis=read(basis_path)
    guard=basis.get('sourceGuard')
    if not isinstance(guard,dict) or not guard:
        raise ValueError('缺原图保护依据')
    root=digest(source)
    if (not rec['validation'].get('valid') or rec['validation'].get('skippedValidation')
        or any(x.get('rootSourceSHA256')!=root for x in (rec,guard,basis))
        or rec['reviewBasisSHA256']!=digest(basis_path)
        or rec['planSHA256']!=digest(plan_path or folder/'plan.json')
        or rec['p0EvidenceSHA256']!=digest(folder/'p0-evidence.json')
        or guard['decisionsSHA256']!=fingerprint(read(folder/'approved-decisions.json'))
        or read(folder/'p0-evidence.json')['guardSHA256']!=fingerprint(guard)
        or guard['surveySHA256']!=digest(rec['surveyJson'])
        or any(guard[k]!=v for k,v in register(source,Path(rec['surveyJson'])).items())):
        raise ValueError('原图、测读、决策或装配产物指纹不符')
    plan=read(plan_path or folder/'plan.json')
    if (plan.get('rootSourceSHA256')!=root or plan.get('sourceChanges')!=guard['changes']
        or plan.get('coincidentLines')!=guard.get('coincidentLines')
        or digest(basis['sourceSurvey'])!=guard['surveySHA256']):
        raise ValueError('写图计划未绑定根图或清理计划')
    if (any('elevationTextMoves' in d for d in (plan,basis,guard))
            or any(c.get('type')=='TDbSymbElevation' and 'grips' in (c.get('expected') or {})
                   for c in guard['changes'])):
        from guarded_elevation_text import require_binding
        jobs=require_binding(plan,basis,root)
        approved=index(read(folder/'approved-decisions.json').get('sourceChanges',[]))
        current=index(guard['changes'])
        if any(approved.get(m['handle'])!=current[m['handle']] for m in jobs):
            raise ValueError('标高移字与原始签认不一致')
    return guard

def add_repair(history, repair):
    targets=repair.get('targetHandles')
    strategy=repair.get('strategy')
    if not nonempty(strategy) or not isinstance(targets,list) or not targets:
        raise ValueError('局修须登记具体策略及对象')
    handles={str(h).strip().upper() for h in targets if nonempty(h)}
    if len(handles)!=len(targets):
        raise ValueError('局修目标重复或缺失')
    strategy=strategy.strip()
    result={h:list(used) for h,used in history.items()}
    for h in handles:
        used=result.setdefault(h,[])
        if strategy in used or len(used)>=2:
            raise ValueError('局修重复或已达两轮上限 '+h)
        used.append(strategy)
    return result


def validate_repair(source, drawing, basis, repair):
    trace(drawing, source, basis, Path(basis).parent)
    if repair.get('originalSHA256')!=digest(source) or repair.get('inputSHA256')!=digest(drawing):
        raise ValueError('局修须绑定原图和上版图纸')
    if any(repair.get(key) for key in ('openingDeletes','columnReplacements','retire','multiFlights')):
        raise ValueError('新增退场须回到装配入口')
    add_repair(read(str(drawing)+'.origin.json').get('repairs',{}),repair)


def stamp(output,source,basis_path,folder,steps,parent=None):
    record = dict(rootSourceSHA256=digest(source),drawingSHA256=digest(output),
        assemblySHA256=digest(Path(folder)/'assembly-receipt.json'),basisSHA256=digest(basis_path),
        steps=[dict(path=str(p),sha=digest(p)) for p in steps])
    if parent:
        history=read(str(parent)+'.origin.json').get('repairs',{})
        repair_file=Path(steps[-1]).parent.parent/'approved-repair.json'
        repair=read(repair_file)
        history=add_repair(history,repair)
        record.update(repairs=history,repairPath=str(repair_file),repairSHA256=digest(repair_file))
    if not parent:
        import os
        lock=Path(os.environ['PLAN_DRAW_RELEASE_LOCK'])
        record.update(lock=str(lock),lockSHA256=digest(lock))
    if parent:
        record['parent']=str(parent)
        record['parentSHA256']=digest(str(parent)+'.origin.json')
    write_new(Path(str(output)+'.origin.json'),record)

def trace(drawing,source,basis_path,folder):
    guard=check_bundle(source,basis_path,folder)
    sha=digest(source)
    current=Path(drawing)
    seen=set()
    while True:
        if current in seen:
            raise ValueError('候选图来源循环')
        seen.add(current)
        rec=read(str(current)+'.origin.json')
        if (rec['rootSourceSHA256']!=sha or rec['drawingSHA256']!=digest(current)
            or rec['assemblySHA256']!=digest(Path(folder)/'assembly-receipt.json')
            or rec['basisSHA256']!=digest(basis_path) or not rec['steps']):
            raise ValueError('候选图来源不符')
        expected=digest(current)
        for item in reversed(rec['steps']):
            p=Path(item['path'])
            step=read(p)
            if (item['sha']!=digest(p) or step['products']['candidate.dwg']!=expected
                or digest(p.parent/'candidate.dwg')!=expected or step['mode'] not in ('write','captions','repair')
                or step['workerSHA256']!=digest(Path(__file__).resolve().parents[1]/'tools/SourcePlan.dll')):
                raise ValueError('原生作业回执不符')
            expected=step['sourceSHA256']
        if not rec.get('parent'):
            if rec.get('repairs'):
                raise ValueError('初版不能附带局修记录')
            if step['mode']!='write' or expected!=sha or not (p.parent/'owned-step.json').is_file():
                raise ValueError('缺标准原生写图链')
            lock=Path(rec['lock'])
            stage=read(lock.parent/'staged-candidate.json')
            loads=lock.parent/'native-loads.json'
            jobs=read(loads)
            if (digest(lock)!=rec['lockSHA256'] or stage['lockSHA256']!=digest(lock)
                or stage['basisSHA256']!=digest(basis_path) or stage['drawingSHA256']!=digest(current)
                or stage['loadsSHA256']!=digest(loads) or jobs[0]['source']!=sha
                or jobs[-1]['output']!=digest(current) or read(lock)['inputs']['planSpec']['sha256']!=digest(Path(folder)/'plan.json')
                or any(digest(j['path'])!=j['sha256'] for j in jobs)):
                raise ValueError('缺标准隔离宿主及发行指纹链')
            break
        if digest(rec['repairPath'])!=rec['repairSHA256']:
            raise ValueError('局修决策被改动')
        repair=read(rec['repairPath'])
        current=Path(rec['parent'])
        previous=read(str(current)+'.origin.json')
        if (len(rec['steps'])!=1 or step['mode']!='repair' or repair.get('originalSHA256')!=sha
                or repair.get('inputSHA256')!=expected
                or rec.get('repairs')!=add_repair(previous.get('repairs',{}),repair)):
            raise ValueError('局修策略或版本链不符')
        if expected!=digest(current) or rec['parentSHA256']!=digest(str(current)+'.origin.json'):
            raise ValueError('局修父版本不符')
    return guard
