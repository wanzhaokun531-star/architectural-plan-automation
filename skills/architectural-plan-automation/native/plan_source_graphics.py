"""Derive missing whole-plan graphics from this survey, floor decisions and shipped templates.

The planner has no project directory search and does not load a previous plan.
Explicitly supplied graphics and protected source operations keep their own contract.
"""
from __future__ import annotations

from collections import defaultdict
import math
from pathlib import Path
import re

from plan_runtime_identity import digest, read
from plan_project_objects import block_use, support_edges, support_groups, zero_assignments
from plan_placement import terrace_edges, elevation_moves
from plan_outer_dims_profile import DEFAULT_AXIS_CIRCLE_OFFSET_MM, CLUSTER_TOL_MM


def _xy(point):
    return (isinstance(point, (list, tuple)) and len(point) >= 2
            and all(type(v) in (float, int) and math.isfinite(v) for v in point[:2]))


def _box(row):
    b = row.get('bounds')
    if b and len(b) == 2 and all(map(_xy, b)):
        return (*b[0][:2], *b[1][:2])
    return None


def _mid(box):
    return [(box[0]+box[2])/2, (box[1]+box[3])/2]


def _inside(p, b, tol=0):
    return all(b[i]-tol <= p[i] <= b[i+2]+tol for i in (0, 1))


def _leaves(obj):
    if obj.get('visibleForPlot') is False:
        return
    if obj.get('text') or obj.get('value'):
        yield str(obj.get('text') or obj['value']).strip()
    for child in obj.get('children', ()):
        yield from _leaves(child)


def _text(row):
    return ''.join(_leaves(row.get('geometry') or {}))


def _rect(row):
    g = row.get('geometry') or {}
    b = _box(row)
    if not b or not g.get('closed') or any(g.get('bulges') or []):
        return False
    vertices = g.get('vertices') or ()
    pts = [tuple(round(x, 2) for x in pt[:2]) for pt in vertices if _xy(pt)]
    if not pts or len(pts) != len(vertices):
        return False
    corners = {(round(b[x], 2), round(b[y], 2)) for x in (0, 2) for y in (1, 3)}
    return len(corners) == 4 and set(pts) == corners and all(
        a[0] == z[0] or a[1] == z[1] for a, z in zip(pts, pts[1:] + pts[:1]))


def _donors(template, std):
    obj = read(template/'native-readback.json')
    if obj['sourceSHA256'].upper() != std['sha256'].upper():
        raise ValueError('轴号母本与现行模板指纹不同')
    donors = {}
    allowed = {s['handle'] for s in std['nativeDonors'] if s['type'] == 'TDbAxisLabelSet'}
    diameter = std['axisReadback']['circleDiameterAt100']
    for row in obj['objects']:
        if row['handle'] not in allowed:
            continue
        e = row['entity']
        lines = [c for c in e['children'] if c['type'] == 'AcDbLine']
        circles = [c for a in e['children'] for c in a.get('children', ())
                   if c['type'] == 'AcDbCircle' and abs(c['diameter']-diameter) < .02]
        number = ''.join(_leaves(e))
        if len(lines) != 1 or len(circles) != 1 or not number:
            continue
        c = circles[0]['center'][:2]
        far = max((lines[0][k][:2] for k in ('start', 'end')), key=lambda pt: math.dist(pt, c))
        dx, dy = (c[j]-far[j] for j in (0, 1))
        if min(abs(dx), abs(dy)) > .02:
            continue
        side = ('west' if dx < 0 else 'east') if abs(dx) > abs(dy) else ('south' if dy < 0 else 'north')
        donors.setdefault((side, number), row['handle'])
    return donors


def _floor_info(plan, basis, floors, mapping, views):
    sheets = (basis['constructionDepth'].get('titleAndArea') or {}).get('sheets') or []
    names = [s.get('layout') for s in sheets]
    if not all(isinstance(x, str) and x.strip() for x in names) or len(set(names)) != len(names):
        raise ValueError('本单图幅名称缺失或重复，须核实楼层对应关系')
    if not basis.get('layouts'):
        basis['layouts'] = names
    layouts = basis['layouts']
    if (len(layouts) != len(floors) or len(set(layouts)) != len(layouts)
            or set(layouts) != set(names) or sorted(views) != list(range(1, len(layouts)+1))):
        raise ValueError('自动分幅需要楼层与图签一一对应，合层或多幅请指定本单视口')
    data = []
    for fc, v in zip(floors, views):
        fl = str(fc['floor']).strip()
        name = layouts[v-1]
        sheet = next(s for s in sheets if s['layout'] == name)
        if fc.get('layout') and fc['layout'] != name:
            raise ValueError('楼层与明确指定的图幅不一致 '+fl)
        if (str(sheet.get('drawingScale', '1:100')).replace('：', ':').replace(' ', '') != '1:100'
                or float(fc.get('plotScale') or 100) != 100):
            raise ValueError('原生自动视口仅支持 1:100，请按本单实际比例指定视口 '+name)
        chains = {d['side']: d for d in plan['dimensions']
                  if d.get('tier') == 2 and str(d.get('floor')) == fl}
        if set(chains) != {'south','north','west','east'}:
            raise ValueError('本层缺少可定位的四侧外围轴线，不能自动确定视口 '+name)
        env = [chains[s]['points'][0][i % 2] for i,s in enumerate(('west','south','east','north'))]
        if env[0] >= env[2] or env[1] >= env[3]:
            raise ValueError('本层定位边界无效 '+name)
        origin = (basis['constructionDepth'].get('floorOrigins') or {}).get(fl)
        if origin is None and len(floors) == 1:
            origin = [0,0]
        data.append(dict(fl=fl, view=v, name=name, sheet=sheet, env=env, origin=origin,
                         floorBounds=_box(fc) or env,
                         rows=mapping[fl], chains=chains, walls=[r for r in mapping[fl] if r['type']=='TDbWall']))
    return sorted(data, key=lambda x:x['view'])


def _axis_coordinate(dim, station, along):
    return [station, along] if dim == 0 else [along, station]


def covered(a, b, axes):
    # Both sides of a break must meet. A nearby parallel wall cannot fill a gap.
    i = int(abs(b[1]-a[1]) > abs(b[0]-a[0]))
    j = 1-i
    if abs(b[j]-a[j]) > .1:
        return False
    lo, hi = sorted((a[i], b[i]))
    spans = [sorted((p[i], q[i])) for p, q in axes
             if max(abs(p[j]-a[j]), abs(q[j]-a[j])) <= .1]
    for u, v in sorted(spans):
        if u <= lo + .1:
            lo = max(lo, v)
    return lo >= hi - .1


def rail_missing(point, rails, axes):
    # Parallel L outlines enclosing the void label. Return a proposed centre,
    # do not infer a beam from a railing.
    corners = []
    for h, vs in rails:
        for a,b,c in zip(vs,vs[1:],vs[2:]):
            if abs(a[1]-b[1]) > .1:
                a,c = c,a
            if (abs(a[1]-b[1]) > .1 or abs(c[0]-b[0]) > .1 or
                    not all(min(a[i],c[i]) < point[i] < max(a[i],c[i]) for i in (0,1))):
                continue
            corners.append((h,a,b,c))
    results = []
    for idx,(h,a,b,c) in enumerate(corners):
        for k,d,e,f in corners[idx+1:]:
            dx,dy = abs(b[0]-e[0]),abs(b[1]-e[1])
            if h == k or not (1 < dx <= 500 and abs(dx-dy) < .1):
                continue
            if abs(a[0]-d[0]) > 1 or abs(c[1]-f[1]) > 1:
                continue
            mid = [[round((u[i]+v[i])/2,3) for i in (0,1)] for u,v in ((a,d),(b,e),(c,f))]
            # Only require the shared straight run up to the inner corner.
            x,y = mid[1]
            x1 = min((b[0], e[0]), key=lambda v:abs(v-a[0]))
            y1 = min((b[1], e[1]), key=lambda v:abs(v-c[1]))
            missing = [direction for direction,p,q in (
                ("横",mid[0],[x1,y]),("纵",mid[2],[x,y1])) if not covered(p,q,axes)]
            if missing:
                results.append(dict(handles=[h,k], tentative=mid, missing=missing))
    return results



def rail_circle_proof(source,actual,side,pos,stations):
    if not any(abs(v-pos)<.1 for v in stations):return None
    rails=[]
    axes=[]
    for h,v in actual.items():
        vs=v.get('vertices') or []
        if v.get('visibleForPlot') is False:continue
        if v.get('layer')=='A-栏杆' and h in source and vs:
            initial=source[h].get('vertices') or source[h].get('geometry',{}).get('vertices',[])
            if len(vs)==len(initial) and all(abs(p[k]-q[k])<.1 for p,q in zip(vs,initial) for k in (0,1)):
                rails.append((h,vs))
        if v.get('layer')=='A-DOTE' and len(vs)==2:axes.append(vs)
    for h,r in source.items():
        if r.get('type') not in ('AcDbMText','AcDbText','TDbText') or r.get('visibleForPlot') is False:continue
        text=_text(r) or ''.join(p.get('value','') for p in r.get('parts',[]) if p.get('kind')=='text')
        if '挑空' not in text:continue
        at=r.get('geometry',{}).get('position') or (r.get('bounds') or [None])[0]
        if not at:continue
        hits=rail_missing(at,rails,[])
        if len(hits)!=1:continue
        item=hits[0]
        a,b,c=item['tentative']
        dim=int(side in ('west','east'))
        end=(c,a)[dim]
        if (abs(b[dim]-pos)<.1 and covered(end,b,axes)
                and (side in ('north','east'))==(end[1-dim]>b[1-dim])):
            return dict(role='void-railing',side=side,coord=pos,room=h,handles=item['handles'])
    return None


def bind_rails(plan,basis,floors,report):
    layers={a['h']:a['layer'] for a in plan.get('layers',[])}
    for floor in floors:
        rails=[(v['handle'],v.get('geometry',{}).get('vertices',[])) for v in floor['rows']
               if layers.get(v['handle'],v.get('layer'))=='A-栏杆']
        for room in plan.get('rooms',[]):
            if str(room.get('floor'))!=str(floor['fl']) or '挑空' not in room.get('name',''):continue
            hits=rail_missing(room['center'],rails,[])
            if len(hits)!=1:
                report['pending'].append(str(floor['fl'])+' 挑空栏杆边界不唯一，待核定位轴')
                continue
            hit=hits[0]
            a,b,c=hit['tentative']
            report.setdefault('voidSupports',[]).append(hit)
            for dim,end in enumerate((c,a)):
                axis=1-dim
                side=(('south','north'),('west','east'))[dim][int(end[axis]>b[axis])]
                lo,hi=sorted((b[axis],end[axis]))
                floor.setdefault('railAxes',[]).append((dim,b[dim],(lo,hi,'+'.join(hit['handles']))))
                d=floor['chains'][side]
                for collection in (plan,basis):
                    chain=next(j for j in collection['dimensions'] if j['key']==d['key'])
                    points=chain['points']
                    if any(abs(p[dim]-b[dim])<=.1 for p in points):continue
                    if not points[0][dim]<b[dim]<points[-1][dim]:raise ValueError('栏杆轴超出本侧主轴范围')
                    pt=points[0][:]
                    pt[dim]=b[dim]
                    points.append(pt)
                    points.sort(key=lambda p:p[dim])


def _wall_spans(floor, dim, station):
    supported = [span for i,x,span in floor.get('railAxes',[]) if i==dim and abs(station-x)<.1]
    for w in floor['walls']:
        a,b = w.get('wallStart'), w.get('wallEnd')
        if not _xy(a) or not _xy(b):
            continue
        if (abs(a[dim]-b[dim]) <= 20 and abs((a[dim]+b[dim])/2-station) <= CLUSTER_TOL_MM
                and abs(a[1-dim]-b[1-dim]) > 1):
            supported.append((min(a[1-dim],b[1-dim]), max(a[1-dim],b[1-dim]), w['handle']))
    for r in floor['rows']:
        if (r['type']=='TDbColumn' or r['handle'] in floor.get('adoptedColumns',set())) and _box(r):
            c=_mid(_box(r))
            if abs(c[dim]-station)<=CLUSTER_TOL_MM:
                supported.append((c[1-dim],c[1-dim],r['handle']))
    return supported


def _axes(plan, basis, floors, std, template, report, make_axes, make_lines):
    """Keep cross-floor logical numbers, side choices and actual extents distinct."""
    if not all(_xy(f['origin']) for f in floors):
        report['pending'].append('缺少各层共同坐标依据，保留现有轴网')
        return
    donor = _donors(template, std)
    if make_lines:
        bind_rails(plan,basis,floors,report)
        from daily_fit import screen_projection
        screen_projection(plan,basis,floors,report)
    diameter = std['axisReadback']['circleDiameterAt100']
    anchor_offset = std['controlFrames']['offsetsAt100'][0]
    for dim, sides in enumerate((('south', 'north'), ('west', 'east'))):
        by_floor, positions = {}, set()
        for f in floors:
            f['adoptedColumns']={r['handle'] for r in plan.get('columnReplacements',[])}
            grid = defaultdict(set)
            for side in sides:
                for p in f['chains'][side]['points']:
                    grid[round(p[dim],2)].add(side)
            by_floor[f['fl']] = grid
            positions.update(round(v-f['origin'][dim],2) for v in grid)
        labels = [str(i+1) for i in range(len(positions))] if dim == 0 else list('ABCDEFGHJKLMNPQRSTUVWXY')
        # Match sub-millimetre differences across registered floors only, never within one floor.
        occupied = defaultdict(set)
        for f in floors:
            for station in by_floor[f['fl']]:
                occupied[round(station-f['origin'][dim],2)].add(f['fl'])
        numbers = {}
        clusters = []
        for pos in sorted(positions):
            if clusters and pos-clusters[-1][0] <= 1 and occupied[pos].isdisjoint(clusters[-1][1]):
                clusters[-1][1].update(occupied[pos])
            else:
                clusters.append((pos,set(occupied[pos])))
            if len(clusters)<=len(labels):
                numbers[pos]=labels[len(clusters)-1]
        for f in floors:
            if any(o['type']=='TDbAxisLabelSet' for o in f['rows']):
                if dim == 0:
                    report['pending'].append(f['name']+' 保留已有原生轴号，未另行覆盖')
                continue
            lo, hi = f['env'][1-dim], f['env'][3-dim]
            from daily_fit import symmetric_offsets
            offsets={side:symmetric_offsets([x for x,sides0 in by_floor[f['fl']].items() if side in sides0],diameter)
                     for side in sides}
            for station, visible in sorted(by_floor[f['fl']].items()):
                supports = _wall_spans(f,dim,station)
                name = f['name']
                if not supports:
                    report['pending'].append(f'{name} 测站 {station:g} 无明确服务对象，保留尺寸测站')
                    continue
                p = round(station-f['origin'][dim],2)
                number = numbers.get(p)
                low, high = min(s[0] for s in supports),max(s[1] for s in supports)
                near = min(low-lo,hi-high)
                ends = [low,high]
                used = []
                for j, side in enumerate(sides):
                    # The open side beyond a local wall is not a through axis.
                    gap = (low-lo,hi-high)[j]
                    if side not in visible or (gap > near + diameter and high-low < (hi-lo)/2):
                        continue
                    if not make_axes:
                        continue
                    handle = donor.get((side,number))
                    if not handle:
                        report['pending'].append(f'{name} {side} 测站 {station:g} 缺可用模板轴号')
                        continue
                    sign = 2*j-1
                    edge = f['placement'][1-dim+2*j]
                    ends[j]=edge+sign*anchor_offset
                    center = edge+sign*DEFAULT_AXIS_CIRCLE_OFFSET_MM
                    shift=offsets[side].get(station,0.)
                    axis = dict(key=f"{f['fl']}-{side}-{number}", number=number, donor=handle,
                                anchor=_axis_coordinate(dim,station,ends[j]),
                                centre=_axis_coordinate(dim,station+shift,center))
                    if shift:
                        axis['nativeCircleOffset']=shift
                    plan['axes'].append(axis)
                    basis['axes'].append(dict(axis, view=f['view'], diameter=diameter))
                    used.append(side)
                if make_lines and ends[1] > ends[0]:
                    plan['lines'].append(dict(a=_axis_coordinate(dim,station,ends[0]),
                                              b=_axis_coordinate(dim,station,ends[1])))
                report['axisSources'].append(dict(floor=f['fl'],direction='x' if dim==0 else 'y',
                    station=station,number=number,handles=[s[2] for s in supports],ends=ends,sides=used))


def _bind_title(sheet, title, areas, changed, report):
    """Use only a unique current-frame pair. Never substitute an old project's donors."""
    if sheet.get('titleSourceHandle') or 'areaSourceHandle' in sheet:
        return sheet.get('titleSourceHandle') == title['handle']
    if (title['handle'] in changed or title.get('layer') not in ('DIM_SYMB','PUB_TEXT')
            or not sheet.get('mirrorToModelSpace') or not _xy(sheet.get('titleAt'))
            or not _xy(sheet.get('modelOrigin')) or sheet.get('drawingScale','1:100')!='1:100'
            or sheet.get('titleModelUnitsPerPaperMM',100)!=100):
        return False
    seed = ''
    if sheet.get('areaTexts') and not sheet.get('isRoof'):
        local = [r for r in areas if '本层建筑面积' in _text(r).replace(' ','')]
        if len(local)!=1 or local[0]['handle'] in changed:
            return False
        seed = local[0]['handle']
    sheet.update(titleSourceHandle=title['handle'], areaSourceHandle=seed,
                 titleModelUnitsPerPaperMM=100)
    report.setdefault('nativeTitles',{})[sheet['layout']] = dict(
        title=title['handle'], area=seed, titleAt=sheet['titleAt'])
    return True


def _source_changes(plan,basis,rows,floors,dec,report):
    """Reduce duplicate paper graphics only on positively identified source sheets."""
    available = {r['name'] for r in plan.get('layerSpecs',[])}
    available.update(r['layer'] for r in rows if r['layer'] in ('LANDSCAPE','DETAIL'))
    changed = {r['h'] for k in ('layers','retire') for r in plan.get(k,[])}
    changed.update(r['handle'] for r in plan.get('columnReplacements',[]))
    def move(row,layer,f,reason):
        h = row['handle']
        if h in changed or row['layer']==layer or layer not in available:
            return
        plan['layers'].append(dict(h=h,type=row['type'],layer=layer))
        basis['layers'].append(dict(handle=h,type=row['type'],layer=layer,view=f['view']))
        report['layerSources'].append(dict(handle=h,original=row['layer'],layer=layer,reason=reason))
        changed.add(h)

    def retire(row,f,proof):
        if row['handle'] not in changed:
            plan['retire'].append(dict(h=row['handle'],type=row['type']))
            report['superseded'].append(dict(handle=row['handle'],floor=f['fl'],basis=proof))
            changed.add(row['handle'])

    owner = {r['handle']:f for f in floors for r in f['rows']}
    from plan_precheck import wardrobes
    furniture={h for group in wardrobes(rows) for h in group['members']}
    make_rooms = 'rooms' not in dec and not plan.get('rooms')
    layers = {('WALL','TDbWall'):'A-WALL',('WINDOW','TDbOpening'):'A-WINDOW',
              ('COLUMN','TDbColumn'):'A-COLUMN'}
    by_role = {'ROOF':'A-屋面','STEP':'A-室外构件','RAILING':'A-栏杆','STAIR':'A-楼梯',
               '阳台栏杆':'A-栏杆','露台栏杆':'A-栏杆','室外栏杆':'A-栏杆','室外台阶':'A-室外构件'}
    for r in rows:
        f = owner.get(r['handle'])
        if f is None:
            continue
        typ,layer = r['type'],r['layer']
        if typ=='TDbWall' and r.get('wallUsage')=='矮墙' and layer!='A-WALL':
            move(r,'A-WALL',f,'天正矮墙按墙用途归层，保留原高和底标高')
            continue
        if r['handle'] in furniture and layer=='0':
            move(r,'A-家具',f,'闭合柜体、双向同分格交叉线及对应外边')
            continue
        roles=dec.get('semanticObjects',{})
        block=(r.get('geometry') or {}).get('blockName','')
        if roles:
            if r['handle']==f['sheet'].get('areaSourceHandle'):
                if f['sheet'].get('insertTitleGroup'):
                    if typ!='TDbText' or not f['sheet'].get('areaTexts'):
                        raise ValueError('面积必须在替换后退出 '+r['handle'])
                    report.setdefault('replaceAfterInsert',[]).append(dict(
                        floor=f['fl'],sourceArea=r['handle'],sourceTitle=f['sheet']['titleSourceHandle']))
                    continue
                # The writer must still be able to clone the original TDbText.
                move(r,'参考-原图框',f,'保留原生面积原型，退出打印范围')
                continue
            if (f['sheet'].get('replaceDefaultBorder') and (
                    (typ=='AcDbBlockReference' and block in roles.get('oldBorders',[])) or
                    (layer in roles.get('oldNoteLayers',[]) and typ in ('AcDbBlockReference','AcDbPolyline')) or
                    (typ=='AcDbText' and '不打印' in layer and plan.get('project')
                     and (r.get('geometry') or {}).get('value','').strip()==plan['project']
                     and f['sheet'].get('titleblockAttributes',{}).get('工程名称')==plan['project']) or
                    (typ=='TDbText' and r['handle'] in roles.get('supersededSheetTexts',[])))):
                # An old border list is not an instruction to delete notes or schedules.
                text=_text(r).strip()
                a,b=r['bounds']
                if (typ=='TDbText' or (typ=='AcDbBlockReference' and
                        (min(b[0]-a[0],b[1]-a[1])<18000 or len(text)>30))):
                    if typ=='AcDbBlockReference':
                        move(r,'A-表格',f,'保留原图说明表和指标表')
                    report.setdefault('originalNotes',[]).append(dict(handle=r['handle'],text=text,type=typ,layout=f['sheet']['layout']))
                    continue
                retire(r,f,'已核对替换的旧图框')
                continue
            if (r['handle'] in roles.get('stairCopies',[]) and
                    ((typ in ('AcDbText','AcDbMText') and _text(r).strip() in ('上','下')) or
                     (typ=='AcDbPolyline' and layer=='DIM_SYMB')) and
                    (any(t['type']=='TDbRectStair' for t in f['rows']) or
                     any(str(a['floor'])==str(f['fl']) for a in dec.get('nativeDetails',{}).get('flights',[])))):
                retire(r,f,'本层楼梯方向重复表达')
                continue
            uses={'fixtures':'A-洁具、厨具','furniture':'A-家具','outdoor':'A-室外构件','railing':'A-栏杆','stairs':'A-楼梯','voids':'A-楼板留洞','floorHatch':'A-PUB-HATCH','symbols':'DIM_SYMB'}
            found=[target for key,target in uses.items() if
                   (typ=='AcDbBlockReference' and block and block in roles.get(key+'Blocks',[])) or
                   (typ in ('AcDbPolyline','AcDbBlockReference','AcDbLine','AcDbArc','AcDbCircle','AcDbEllipse','AcDbHatch') and r['handle'] in roles.get(key,[]))]
            if len(found)>1:
                raise ValueError('源对象用途冲突 '+r['handle'])
            if found:
                move(r,found[0],f,'原图单件或定义用途登记')
                continue
        if layer=='A-房间名称' and make_rooms:
            g = r.get('geometry') or {}
            label = _text(r)
            p = g.get('position')
            if (typ=='AcDbText' and _xy(p) and re.fullmatch(r'[\w（）()·、\- ]{1,24}',label)
                    and not re.search('面积|[㎡²]|m2',label,re.I) and f['fl'].isdigit()
                    and _inside(p,f['floorBounds']) and r['handle'] not in changed):
                plan['rooms'].append(dict(h=r['handle'],name=label,center=p[:2],floor=int(f['fl'])))
            else:
                report['pending'].append('房名保留原文，需核实 '+r['handle'])
            continue
        dest = layers.get((layer,typ))
        if layer.upper() in by_role and typ not in ('TDbText','AcDbText','AcDbMText','TDbDimension2','TDbWall','TDbOpening','TDbColumn'):
            dest = by_role[layer.upper()]
        if layer=='FURNITURE' and typ=='AcDbBlockReference':
            block = block_use(r)
            dest = 'A-洁具、厨具' if re.search('洁具|厨具|坐便|马桶|洗手盆|淋浴|浴缸|灶台|水槽|洗菜盆',block) else 'A-家具'
        if dest:
            move(r,dest,f,'原生类型与专用层')
    ref = '参考-原图框'
    for f in floors:
        env = f['env']
        def contains(b):
            return b and _inside(env[:2],b,1) and _inside(env[2:],b,1)
        drawings = [r for r in rows if r['type']=='TDbDrawingName' and _box(r)
                    and _text(r)==f['sheet'].get('drawingTitle')]
        frames = [r for r in rows if r['type']=='AcDbBlockReference' and r['layer']=='0'
                  and plan['project'] and plan['project'] in _text(r) and contains(_box(r))
                  and _box(r)[3]>_box(r)[1]
                  and abs((_box(r)[2]-_box(r)[0])/(_box(r)[3]-_box(r)[1])-math.sqrt(2)) < .02
                  and len(drawings)==1 and _inside(_mid(_box(drawings[0])),_box(r))
                  and sum(_inside(_mid(other['env']),_box(r)) for other in floors)==1]
        if len(frames)!=1 or not f['sheet'].get('replaceDefaultBorder'):
            continue
        outer = _box(frames[0])
        move(frames[0],ref,f,'本单图框、原生图名与项目相符')
        # An older frame may have a projecting project-name cell above its upper left.
        for r in rows:
            b = _box(r)
            if (r['type']=='AcDbPolyline' and _rect(r) and abs(b[0]-outer[0])<.1
                    and abs(b[1]-outer[3])<.1 and b[2]<outer[2] and b[3]-b[1]<3000
                    and any(t['type']=='AcDbText' and (t.get('geometry') or {}).get('visibleForPlot') is False
                            and t['geometry'].get('value')==plan['project'] and _box(t)
                            and _inside(_box(t)[:2],b) and _inside(_box(t)[2:],b) for t in rows)):
                move(r,ref,f,'原框左上附接的不打印项目名称单元格')
        def clean(v):
            return re.sub(r'[\s:：]','',v).replace('㎡','m2').replace('²','2')
        areas = {clean(v) for v in f['sheet'].get('areaTexts',())}
        matches = [r for r in rows if r['type']=='TDbText' and _box(r)
                   and _inside(_mid(_box(r)),outer) and clean(_text(r)) in areas
                   and '建筑面积' in _text(r)]
        if not _bind_title(f['sheet'], drawings[0], matches, changed, report):
            move(drawings[0],ref,f,'同名原生图名由本单图签重建')
            report['pending'].append(f['name']+' 原生图名与本层面积原型需核对')
        for row in matches:
            if f['sheet'].get('insertTitleGroup') and row['handle']==f['sheet'].get('areaSourceHandle'):
                continue  # Native title QA checks the replacement and requires the old seed to be absent.
            move(row,ref,f,'本单同值建筑面积由图签重建')
        # The source-side note column shares an entire edge with the identified border.
        annexes = [r for r in rows if r['type']=='AcDbPolyline' and r['layer']=='0' and _rect(r)
                   and all(abs(_box(r)[i]-outer[j])<.1 for i,j in ((0,2),(1,1),(3,3)))]
        for annex in annexes:
            box = _box(annex)
            notes = [r for r in rows if r['type']=='TDbText' and r['layer']=='PUB_TEXT'
                     and _box(r) and _inside(_mid(_box(r)),box)]
            if not any('层高' in _text(r) for r in notes):
                continue
            move(annex,ref,f,'原图框附表边界')
            for r in notes:
                move(r,ref,f,'保留原图框附表文字')
            for r in rows:
                b = _box(r)
                if (r['layer']=='0' and r['type'] in ('AcDbPolyline','AcDbLine') and b and
                        abs(b[0]-box[0])<.1 and abs(b[2]-box[2])<.1 and b[1]==b[3] and _inside(_mid(b),box)):
                    move(r,ref,f,'保留原图框附表分隔线')
        # Only replace complete sets of matching border dimensions with same-floor chains.
        sides = {(d['side'], d['tier']) for d in plan['dimensions'] if str(d.get('floor'))==f['fl']
                 and d.get('side') and d.get('tier') and len(d.get('points') or ())>=2}
        if not all((s,t) in sides for s in f['chains'] for t in (1,2,3)):
            continue
        refs = [r for r in rows if r['layer']=='DOTE' and r['type']=='AcDbPolyline'
                and _rect(r) and contains(_box(r)) and _inside(_box(r)[:2],outer)
                and _inside(_box(r)[2:],outer)]
        confirmed = []
        for r in refs:
            b = _box(r)
            match = defaultdict(list)
            for d in rows:
                if d['type']!='TDbDimension2' or d['layer']!='PUB_DIM':
                    continue
                pts = d.get('grips') or []
                if len(pts)<2 or not all(_xy(p) and _inside(p,b,1) for p in pts[:2]):
                    continue
                for i,v in enumerate(b):
                    j = 1-i%2
                    if (all(abs(p[i%2]-v)<.1 for p in pts[:2])
                            and abs(pts[0][j]-pts[1][j]) >= .5*(env[j+2]-env[j])):
                        match[i].append(d)
            if len(match)==4 and all(len(ds)==1 for ds in match.values()):
                confirmed.append(b)
                for ds in match.values():
                    retire(ds[0],f,'原四侧尺寸均落在辅助框 '+r['handle']+'，已有本层三道尺寸')
                retire(r,f,'四侧原尺寸配套辅助框')
        if len(confirmed)>=2:
            for r in refs:
                b = _box(r)
                if all(_inside(b[:2],c) and _inside(b[2:],c) for c in confirmed):
                    move(r,ref,f,'原尺寸框内层参考矩形，保留原对象')
    for r,layer,f,reason in zero_assignments(rows,floors,changed,_text):
        move(r,layer,f,reason)
    report['unassignedLayer0'] = [r['handle'] for r in rows if r['layer']=='0' and r['handle'] not in changed]
    if report['unassignedLayer0']:
        report['pending'].append('不能凭零层或外观删除散线与独立块，原位保留，见 unassignedLayer0')


def _place_outer_chains(data, plan, basis, report):
    """Move the normal origin of the three tiers together. Never shift measured stations."""
    keys = ('west','south','east','north')
    for f in data:
        edges = terrace_edges(f['rows'],f['env'])
        if edges:
            report['terracePlacement'][f['fl']] = dict(edges)
        groups = [g for g in report['exteriorProfiles'] if g['floor']==f['fl']]
        supports = support_edges(groups,edges,f['env'])
        if supports:
            report.setdefault('supportPlacement',{})[f['fl']] = supports
            edges.update(supports)
        if not edges:
            continue
        for side,proof in edges.items():
            f['placement'][keys.index(side)] = proof['coord']
            k = keys.index(side)%2
            for obj in (plan,basis):
                for d in obj.get('dimensions', ()):
                    if (str(d.get('floor'))!=f['fl'] or d.get('side')!=side or
                            d.get('key')!=f"{f['fl']}-{side}-t{d.get('tier')}" or d.get('tier') not in (1,2,3)):
                        continue
                    for pt in d['points']:
                        pt[k] = proof['coord']
                    d['baseline'][k] = proof['coord'] + (1 if k==1 else -1)*d['offset']
    if report['terracePlacement']:
        basis.setdefault('axisRoles',{})['sourceTerracePlacement'] = True


def _panel(f,plan,std,report,generated_details):
    sheet = f['sheet']
    size = str(sheet.get('paperSize') or 'A3').upper()
    name = f['name']
    if size not in ('A2','A3'):
        raise ValueError(name+' 需按本单纸张提供视口，自动分幅支持横向 A2/A3')
    width,height = (594,420) if size=='A2' else (420,297)
    strip = sheet.get('bottomStripBox') or []
    vertical = sheet.get('bottomStripOrientation')=='vertical'
    if len(strip)>=4:
        vertical = strip[3]-strip[1] > strip[2]-strip[0]
    # Mirror the fixed paper-space Y centres used by the two native builders.
    if generated_details and not vertical:
        plan['pageDetails'].append(dict(name=name,size=size,notes=[]))
    detail = next((d for d in plan['pageDetails'] if d['name']==name),None)
    if detail and detail.get('size')!=size:
        raise ValueError(name+' 纸张与页面明细不一致')
    y = (213. if size=='A2' else 155.) if detail else 156.5
    left,bottom,right,top = max(16.,float(sheet.get('sourceNotesMarginMM',0))),10.,width-10.,height-10.
    if len(strip)>=3:
        if vertical:
            right = min(right,strip[0]-1.)
        else:
            left = max(left,strip[0])
            right = min(right,strip[2])
            bottom = max(bottom,strip[3]+1 if len(strip)>3 else strip[1]+56.)
    strip_limit = bottom
    title = sheet.get('titleAt')
    if _xy(title):
        if title[1] < y:
            bottom = max(bottom,title[1]+7)
        else:
            top = min(top,title[1]-18)
    half_y = min(y-bottom,top-y)
    x = (left+right)*.5
    margin = DEFAULT_AXIS_CIRCLE_OFFSET_MM + std['axisReadback']['circleDiameterAt100']/2
    a,b,c,d = f['placement']
    ext = [a-margin,b-margin,c+margin,d+margin]
    def include(point, radius=0.):
        for i in (0,1):
            ext[i]=min(ext[i],point[i]-radius)
            ext[i+2]=max(ext[i+2],point[i]+radius)
    for row in f['rows']:
        if (_box(row) and (row['type'] in ('TDbWall','TDbColumn','TDbOpening','TDbSymbElevation')
                          or row['layer'] in ('STEP','ROOF','RAILING','STAIR','A-楼梯','FURNITURE','A-房间名称'))):
            include(_box(row)[:2])
            include(_box(row)[2:])
    for axis in plan.get('axes',()):
        if str(axis.get('key','')).startswith(f['fl']+'-') and _xy(axis.get('centre')):
            include(axis['centre'],std['axisReadback']['circleDiameterAt100']/2)
    for chain in plan.get('dimensions',()):
        if str(chain.get('floor'))==f['fl'] and _xy(chain.get('baseline')):
            include(chain['baseline'],500)
    needed = [(ext[i+2]-ext[i])/100+1. for i in (0,1)]
    # A short title in a free corner need not consume the entire width of the sheet.
    corner = (needed[1]>2*half_y and not vertical and _xy(title) and title[1]<y
              and len(strip)==4 and title[0]<x and title[1]+7>strip_limit)
    if corner:
        half_y = min(y-strip_limit,top-y,(needed[1]+4)/2)
    capacity = [right-left,2*half_y]
    if any(a>b+.001 for a,b in zip(needed,capacity)):
        raise ValueError(f'{name} 本单按 1:100 至少需 {needed[0]:.1f}×{needed[1]:.1f} mm，'
                         f'可用 {capacity[0]:.1f}×{capacity[1]:.1f} mm，请调整本单图签或分幅')
    w,h = [min(maximum,math.ceil(need+25)) for need,maximum in zip(needed,capacity)]
    center = _mid(ext)
    origin = sheet.get('modelOrigin')
    if _xy(origin) and sheet.get('mirrorToModelSpace'):
        for i,half in enumerate((w*50,h*50)):
            center[i] = max(ext[i+2]-half+50,min(ext[i]+half-50,origin[i]+100*(x,y)[i]))
    if corner:
        texts = [sheet.get('drawingTitle') or name,*(sheet.get('areaTexts') or [])]
        right_limit = title[0]+max(80, max(len(str(s)) for s in texts)*5+12)
        high_limit = title[1]+9
        def overlaps_title(mx,my):
            return x+(mx-center[0])/100<right_limit and y+(my-center[1])/100<high_limit
        if (overlaps_title(f['env'][0]-550,b-margin)
                or overlaps_title(a-margin,f['env'][1]-550)
                or any(overlaps_title(*_box(r)[:2]) for r in f['rows'] if _box(r)
                       and r['layer'] in ('ROOF','STEP','RAILING','STAIR','WALL','WINDOW','FURNITURE','A-房间名称'))
                or any(overlaps_title(axis['centre'][0]-400,axis['centre'][1]-400)
                       for axis in plan.get('axes',()) if str(axis.get('key','')).startswith(f['fl']+'-'))):
            raise ValueError(name+' 图名与平面排布净空不足，请调整本单图签或分幅')
        report.setdefault('cornerTitleClearance',{})[f['fl']] = [right_limit,high_limit]
    viewport = [x-w/2,y-h/2,x+w/2,y+h/2]
    if sheet.get('viewportPaperBox') and sheet['viewportPaperBox']!=viewport:
        raise ValueError(name+' 已指定纸面视口，请提供配套的模型视口参数')
    sheet['viewportPaperBox'] = viewport
    native = report.get('nativeTitles',{}).get(name)
    if native and not vertical and title[1]<y:
        # A native title uses a lower-left anchor. Keep the model copy out
        # of the plotted viewport, even when its centre shifted for coverage.
        bottom_edge = min(viewport[1], (center[1]-h*50-origin[1])/100)
        anchor = min(title[1], bottom_edge-10)
        if anchor < title[1]:
            if anchor >= strip_limit+8*len(sheet.get('areaTexts') or ())+2:
                sheet['titleAt'] = native['placedAt'] = [title[0],anchor]
            else:
                report['pending'].append(name+' 图名组与视口、底栏净空待核')
    attrs = sheet.get('titleblockAttributes') or {}
    plan['panels'].append(dict(name=name,title=sheet.get('drawingTitle') or name,
        code=attrs.get('图号值') or '待核',level='平面',center=center,paperX=x,width=w,height=h))
    report['views'].append(dict(floor=f['fl'],layout=name,paperSize=size,scale=100,
        axisEnvelope=f['env'],placementEnvelope=f['placement'],contentBounds=ext,paperViewport=viewport,
        modelViewport=[center[0]-w*50,center[1]-h*50,center[0]+w*50,center[1]+h*50]))


def _separate_sheet_edges(data,plan,report):
    """Keep the mirrored top/bottom border of a stacked sheet out of neighbouring viewports."""
    views = {v['floor']:v for v in report['views']}
    panels = {p['name']:p for p in plan['panels']}
    stacks = []
    for f in data:
        sheet = f['sheet']
        origin = sheet.get('modelOrigin')
        if not sheet.get('mirrorToModelSpace') or not _xy(origin):
            continue
        v = views[f['fl']]
        width,height = (59400,42000) if v['paperSize']=='A2' else (42000,29700)
        x,y = origin[:2]
        if v['scale']!=100 or not y<v['contentBounds'][1]<v['contentBounds'][3]<y+height:
            continue
        stacks.append((f,v,x,y,width,height))
    # Keep 1 mm of paper on either side of the viewport cut, without moving any source geometry.
    gap = 100.
    for f,v,x,y,width,height in stacks:
        low = v['modelViewport'][3]+gap-height
        high = v['modelViewport'][1]-gap
        targets = []
        for _,other,*_rest in stacks:
            if v is other:
                continue
            a,b,c,d = other['modelViewport']
            if x+width<=a or x>=c:
                continue
            bounds = other['contentBounds']
            if bounds[1]>v['contentBounds'][3]:
                high = min(high,bounds[1]-2*gap-height)
                targets.append((other,'above'))
            elif bounds[3]<v['contentBounds'][1]:
                low = max(low,bounds[3]+2*gap)
                targets.append((other,'below'))
        if not targets:
            continue
        if low>high:
            report['pending'].append(f['name']+' 相邻模型图框间距不足，需核实分幅')
            continue
        y2 = max(low,min(y,high))
        # A disjoint frame must never be dragged into a viewport just to align margins.
        if not any(other['modelViewport'][1]-gap < (y+height if role=='above' else y)
                   < other['modelViewport'][3]+gap for other,role in targets):
            continue
        shifts = []
        for other,role in targets:
            box = other['modelViewport']
            dy = max(0.,y2+height+gap-box[1]) if role=='above' else min(0.,y2-gap-box[3])
            if not dy:
                continue
            bb = other['contentBounds']
            if box[1]+dy>bb[1]-gap or box[3]+dy<bb[3]+gap:
                raise ValueError(other['layout']+' 相邻图框与应有图元净距不足，请核对本单分幅')
            box[1] += dy
            box[3] += dy
            panels[other['layout']]['center'][1] += dy
            shifts.append(dict(layout=other['layout'],dy=dy))
        f['sheet']['modelOrigin'] = [x,y2]
        report.setdefault('mirrorClearance',[]).append(dict(layout=f['name'],oldOrigin=[x,y],
            modelOrigin=[x,y2],viewportShifts=shifts))


def fit_stacked_panels(plan, basis):
    """Fit overlapping, full-size A2 plans to their own four rows of axis bubbles.

    Preserve the original X and scale. The managed writer uses paperY only on
    these plans. A sheet that cannot hold its complete grid needs re-layout.
    """
    if (plan.get('plotScale',100)!=100 or plan.get('pageDetails') or
            not (basis.get('constructionDepth') or {}).get('titleAndArea',{}).get('sheets')):
        return
    panels = plan.get('panels') or []
    sheets = {s['layout']:s for s in basis['constructionDepth']['titleAndArea']['sheets']}
    candidates = []
    for view, panel in enumerate(panels, 1):
        sheet = sheets.get(panel['name'], {})
        strip = sheet.get('bottomStripBox') or []
        if (sheet.get('paperSize')!='A2' or not sheet.get('mirrorToModelSpace')
                or sheet.get('viewportPaperBox') or sheet.get('bottomStripOrientation')!='horizontal'
                or len(strip)!=4 or panel.get('detail') or panel.get('notesView')):
            continue
        axes = [z for z in plan.get('axes',()) if z.get('view')==view and _xy(z.get('centre'))]
        if {z.get('side') for z in axes} != {'N','S','E','W'}:
            continue
        x,y = panel['center']
        w,h = panel['width']*50, panel['height']*50
        ys = [z['centre'][1] for z in axes]
        # Include the 400 mm radius and a further 4 mm of paper on each side.
        lo,hi = min(ys)-800, max(ys)+800
        if not y-h <= lo+350 < hi-350 <= y+h:
            raise ValueError(panel['name']+' 原视口未完整覆盖本层轴号，请核实分幅')
        candidates.append((view,panel,(x-w,y-h,x+w,y+h),lo,hi,strip[3]))
    updated = list(panels)
    for view,panel,box,lo,hi,strip in candidates:
        for index,other,b,bottom,top,_ in candidates:
            if (index==view or min(box[2],b[2])<=max(box[0],b[0])
                    or min(box[3],b[3])<=max(box[1],b[1])):
                continue
            if min(hi,top)>max(lo,bottom):
                raise ValueError(panel['name']+' 相邻图幅轴号包络重叠，不能自动裁剪')
            if not (box[1]<top and box[3]>bottom or b[1]<hi and b[3]>lo):
                continue
            height=(hi-lo)/100.
            lower=strip+4.
            upper=410.
            if height>upper-lower:
                raise ValueError(panel['name']+' 1:100 完整轴网与底栏之间空间不足')
            updated[view-1]=dict(panel,center=[panel['center'][0],(lo+hi)/2],
                                 height=height,paperY=(lower+upper)/2,separateMirrors=True)
    plan['panels']=updated


def validate_panels(plan,basis):
    """Reject an empty/invalid panel list before a named sheet job reaches CAD."""
    sheets = ((basis.get('constructionDepth') or {}).get('titleAndArea') or {}).get('sheets') or []
    required = [s.get('layout') for s in sheets if s.get('layout')]
    if not sheets:
        return
    if len(required)!=len(sheets):
        raise ValueError('本单图签缺少布局名称，请先核实楼层与图幅的对应关系')
    panels = plan.get('panels') or []
    names = [p.get('name') for p in panels]
    if (len(set(names))!=len(names) or len(set(required))!=len(required)
            or any(n not in names for n in required)
            or any(n not in names for n in basis.get('layouts') or [])):
        raise ValueError('本单图签与可打印视口不对应，请用本单体检及项目决定重新装配 '+str(required))
    for p in panels:
        if (not _xy(p.get('center')) or not _xy([p.get('width'),p.get('height')])
                or not _xy([p.get('paperX',0),0])
                or min(p['width'],p['height'])<=0 or not p.get('name')):
            raise ValueError('本单模型视口的中心或尺寸无效 '+str(p.get('name')))


def derive(plan,basis,dec,rows,floors,mapping,views,guarded):
    sheets = (basis['constructionDepth'].get('titleAndArea') or {}).get('sheets') or []
    if not sheets or plan.get('panels'):
        validate_panels(plan,basis)
        return None
    if not floors:
        raise ValueError('本单有图签但没有楼层依据，无法推导视口')
    template = Path(__file__).resolve().parents[1]/'assets'/'annotation-template'
    std = read(template/'standard.json')
    data = _floor_info(plan,basis,floors,mapping,views)
    report = dict(contract='plan.source-derivation.v1',sourceSHA256=plan['sourceSHA256'],
                  standardSHA256=digest(template/'standard.json'),guarded=guarded,
                  views=[],axisSources=[],pending=[],superseded=[],layerSources=[],exteriorProfiles=[])
    graphics = dec.get('sheetGraphics') or {}
    keys = ('layers','retire','rooms','datums','columnReplacements','axes','lines','frames','panels','pageDetails')
    before = {k:len(plan.get(k) or []) for k in keys}
    if not guarded:
        registrations = [dict(floor=f['fl'],origin=f['origin'],bounds=f['floorBounds'])
                         for f in data if _xy(f['origin'])]
        if 'columnReplacements' not in dec and not plan.get('columnReplacements'):
            report['exteriorProfiles'] = support_groups(rows,registrations)
        if report['exteriorProfiles']:
            report['pending'].append('平面外挑柱轴有依据，原生柱类型、底标高和高度未确认，保留轮廓')
        if 'layers' not in dec and 'retire' not in dec:
            _source_changes(plan,basis,rows,data,dec,report)
    else:
        report['pending'].append('根图核账模式仅按已批准的源对象决定执行')
    if 'datums' not in dec:
        report['sourceElevations'] = [r['handle'] for r in rows if r['type']=='TDbSymbElevation']
    make_axes = 'axes' not in dec and not plan['axes']
    make_lines = 'lines' not in graphics and not plan['lines'] and make_axes
    report['terracePlacement'] = {}
    for f in data:
        f['placement'] = list(f['env'])
    if (make_lines and 'frames' not in graphics and not plan['frames'] and not dec.get('measuredStations')
            and isinstance(basis.get('axisRoles',{}),dict)):
        if report['exteriorProfiles']:
            basis.setdefault('axisRoles',{})['supportRegistrations'] = registrations
        _place_outer_chains(data,plan,basis,report)
    if make_axes and make_lines and dec.get('sourceGrid'):
        from plan_grid import layout
        grid=dec['sourceGrid']
        report['sourceGridActive']=True
        report['pending'].extend('A32 配准不足 '+str(p) for p in grid['pending'])
        layout(grid,data,plan,basis,_donors(template,std),report,std['axisReadback']['circleDiameterAt100'])
    elif make_axes:
        _axes(plan,basis,data,std,template,report,make_axes,make_lines)
    if not guarded and make_lines and 'datums' not in dec:
        retired = {x['h'] for x in plan['retire']}
        kept = [r for r in rows if r['handle'] not in retired]
        jobs = elevation_moves(kept,plan['lines'],report)
        if jobs:
            plan['elevationTextMoves'] = jobs
            basis['elevationTextMoves'] = jobs
            report['elevationTextMoves'] = jobs
    if 'frames' not in graphics and not plan['frames']:
        offsets = std['controlFrames']['offsetsAt100']
        if len(offsets)!=std['controlFrames']['countPerPlan']:
            raise ValueError('当前模板的辅助框数量与偏距不一致')
        for f in data:
            a,b,c,d = f['placement']
            plan['frames'].extend([[a-g,b-g,c+g,d+g] for g in offsets])
    generated_details = 'pageDetails' not in graphics and not plan['pageDetails']
    auto_viewports = not any(f['sheet'].get('viewportPaperBox') for f in data)
    for f in data:
        _panel(f,plan,std,report,generated_details)
    if auto_viewports and not guarded and report.get('supportPlacement'):
        _separate_sheet_edges(data,plan,report)
    validate_panels(plan,basis)
    report['added'] = {k:len(plan.get(k) or [])-before[k] for k in keys}
    return report
