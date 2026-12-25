"""Read-only section candidates and detail reference checks on registered plans."""
from collections import defaultdict
from math import dist
import re

from p0_axes import TOL_MM
from p0_holes import _in_region, _installed_symbols
from rule_axis_scope import noncollinear, report
from rule_geometry import straight
from rule_observations import values
from rule_sheet_evidence import measurement
from rule_window_details import near


def flight_bands(stair, dimensions, arrows, enclosure):
    """Only full-width parallel tread strokes at the bound going, with a native route."""
    width, going = dimensions.get('widthMM'), dimensions.get('goingMM')
    if (not width or not going or width<=0 or going<=0 or len(enclosure)!=2
            or stair.get('type')!='TDbRectStair' or stair.get('visibleForPlot') is False):
        return []
    groups = defaultdict(dict)
    for idx,p in enumerate(stair.get('parts',[])):
        if (p.get('kind')!='line' or not p.get('visibleForPlot',True)
                or p.get('layer')!=stair.get('layer')):
            continue
        edge = straight(p.get('a'),p.get('b'))
        if not edge:
            continue
        i,y,lo,hi = edge
        if (not near(hi-lo,width) or lo<enclosure[0][i]-TOL_MM or hi>enclosure[1][i]+TOL_MM
                or not enclosure[0][1-i]<=y<=enclosure[1][1-i]):
            continue
        groups[i,round(lo,5),round(hi,5)][round(y,5)] = idx
    bands = []
    for (i,lo,hi),lines in groups.items():
        stations = sorted(lines)
        # At least two adjacent measured intervals, excluding isolated landing edges.
        sequences = []
        for y in stations:
            if any(near(y-going,v) for v in stations):
                continue
            run = [y]
            for p in stations:
                if near(p-run[-1],going):
                    run.append(p)
            if len(run)>=3:
                sequences.append(run)
        if not sequences:
            continue
        run = max(sequences,key=len)
        routes = set()
        for pts in arrows:
            for a,b in zip(pts,pts[1:]):
                route = straight(a,b)
                if not route:
                    continue
                j,c,u,v = route
                if (j!=i and lo<c<hi and min(v,run[-1])-max(u,run[0])>=going-TOL_MM):
                    routes.add(c)
        if routes:
            bands.append(dict(axis=i,span=[lo,hi],routes=sorted(routes),stations=run,
                              partIndices=[lines[y] for y in run]))
    return bands


def common_cut(flights):
    """Prefer the widest shared interval split at the actual route lines."""
    if not flights or any(not sets for sets in flights.values()):
        return None
    candidates = []
    for axis in (0,1):
        cuts = sorted({x for sets in flights.values() for band in sets if band['axis']==axis
                       for x in (*band['span'],*band['routes'])})
        for a,b in zip(cuts,cuts[1:]):
            if b-a<=2*TOL_MM:
                continue
            x = (a+b)/2
            hits = {}
            for h,sets in flights.items():
                found = [d for d in sets if d['axis']==axis and d['span'][0]<x<d['span'][1]]
                if len(found)!=1:
                    break
                hits[h] = found[0]
            if len(hits)==len(flights):
                candidates.append(dict(axis=axis,commonMM=x,interval=[a,b],hits=hits))
    return max(candidates,key=lambda c:c['interval'][1]-c['interval'][0],default=None)


def check_section(rows,audit,source,emit):
    reg = measurement(rows,'A27','registered-axis-numbers')
    approved = (audit.b.get('constructionDepth') or {}).get('stairs') or []
    evidence = measurement(rows,'SE08','local-stair-input')
    if (not approved or not evidence or reg.get('pending') or rows.get('A27',{}).get('status')!='partial'
            or len({s.get('floor') for s in approved})!=len(approved)):
        return
    records = [s for s in audit.depth.get('returnStairAudit',[]) if s.get('handle')]
    flights, details = {}, {}
    for step in approved:
        h = step.get('handle')
        floor = str(step.get('floor'))
        matches = [r for r in records if r['handle']==h and str(r.get('floor'))==floor]
        control = reg.get('controls',{}).get(floor,{})
        mat = control.get('transform') or []
        if (not h or h in details or len(matches)!=1 or len(mat)!=6 or mat[:4]!=[1,0,0,1]
                or not noncollinear([p['common'] for p in control.get('anchors',[]) if p.get('common')])
                or not evidence.get(h,{}).get('hosts') or source.get(h,{}).get('type')!='TDbRectStair'):
            return
        r = matches[0]
        native = r.get('native') or {}
        dims = r.get('dimensions') or {}
        params = (step.get('execution') or {}).get('parameters') or {}
        obj = audit.model.get(h,{})
        if (not native.get('drawingSHA256') or native['drawingSHA256']!=audit.sha
                or not near(params.get('goingMM'),dims.get('goingMM'))
                or not near(params.get('flightMM'),dims.get('widthMM'))
                or not step.get('layout') or step['layout'] not in audit.paper
                or not step.get('expectedDirections')
                or sorted(step['expectedDirections'])!=sorted(t for t in values(obj) if t in ('上','下'))):
            return
        bands = flight_bands(obj,dims,native.get('arrows') or [],r.get('wallFaces') or [])
        details[h] = dict(floor=floor,layout=step['layout'],sourceBounds=source[h].get('bounds'),
                          reopenedBounds=obj.get('bounds'),bands=bands,transform=mat,
                          routeIssues=r.get('problems') or [])
        flights[h] = [dict(b,**{k:[v+mat[4+b['axis']] for v in b[k]] for k in ('span','routes')})
                      for b in bands]
    if set(flights)!=set(evidence):
        return
    cut = common_cut(flights)
    if cut:
        i = cut['axis']
        for h,band in cut.pop('hits').items():
            c = cut['commonMM']-details[h]['transform'][4+i]
            details[h]['crossings'] = [[c,y] if i==0 else [y,c] for y in band['stations']]
            details[h]['partIndices'] = band['partIndices']
    auxiliary = [dict(floor=x.get('floor'),basis=x.get('basis'),shortfallMM=x.get('shortfallMM'))
                 for x in audit.depth.get('returnStairAudit',[]) if not x.get('handle')]
    result = dict(stairs=details,candidate=cut,excludedAuxiliary=auxiliary,referenceFloor=reg.get('referenceFloor'),
                  registrationMode=reg.get('mode'),viewDirection=None,sectionNumber=None,drawn=False)
    outcome = '取得穿梯几何候选。' if cut else '未能选出共同穿梯位置。'
    report(rows,emit,'B06','stair-section-candidate',result,details,[],[] if cut else list(details),
           '按同版原生双跑梯足宽踏步线、踏宽、箭头及共同墙端点平移配准筛选。'+outcome+
           '未确认通行、特殊梯段、剖视方向或编号，未落图。')


def detail_hints(document):
    """Find possible target references only. Page setup, PD codes and floor numbers are not targets."""
    pattern = re.compile(r'详图|节点|索引|详见(?!\s*[\w.-]+\.json\b)|detail(?:s|index|ref|target|sheet|number)?$|callout',re.I)
    def contains(value):
        if isinstance(value,dict):
            return any(v and (pattern.search(k) or contains(v)) for k,v in value.items())
        if isinstance(value,list):
            return any(contains(v) for v in value)
        return isinstance(value,str) and pattern.search(value)
    return sorted(k for k,v in document.items() if v and (pattern.search(k) or contains(v)))


def locate_region(regions,leader,placements):
    code,wall = leader['code'],leader['wall']
    found = []
    for region in regions:
        if (str(region['floor'])!=str(leader['floor']) or not region['expected'].get(code)
                or wall not in region['sourceHandles'] or not _in_region(region,leader['point'])):
            continue
        explicit = region.get('hostWallsByCode',{}).get(code)
        method = 'hostWallsByCode'
        if explicit:
            if wall not in explicit:
                continue
        else:
            bound = [x for x in placements if code=='PD1' and x.get('wall')==wall
                     and str(x.get('floor'))==str(region['floor']) and x.get('leader')
                     and dist(x['leader'][0][:2],leader['point'][:2])<=TOL_MM]
            if len(bound)!=1:
                continue
            method = 'pd1Placement'
        found.append((str(region['floor'])+'/'+region['id'],method))
    return found[0] if len(found)==1 else None


def check_indexes(rows,audit,source,emit):
    from p0_axes import _ends
    from shapely.geometry import LineString,Point
    inp = getattr(audit,'label_inputs',{}) or {}
    regions = (inp.get('detailInputs') or {}).get('holeRegions') or []
    evidence = measurement(rows,'B03','native-hole-leader-routing')
    leaders = evidence.get('leaders') or {}
    if not regions or not leaders or not all(isinstance(r,dict) and
            all(r.get(k) for k in ('id','floor','polygon','expected','sourceHandles')) for r in regions):
        return
    depth = audit.b.get('constructionDepth') or {}
    placements = (depth.get('pd1HostAudit') or {}).get('pd1Placement') or []
    issues = []
    blocks,labels = _installed_symbols(audit.model.values(),issues)
    wanted = {(str(r['floor'])+'/'+r['id'],code):n for r in regions
              for code,n in r['expected'].items() if n}
    groups,unresolved,used = defaultdict(list),[],set()
    for h,item in leaders.items():
        point,code,wall = item.get('point'),item.get('code'),item.get('wall')
        if (not point or not wall or not code or not item.get('connected')
                or item.get('actual')!=[code] or item.get('layout') not in (item.get('views') or [])
                or item.get('collisions')):
            unresolved.append(h)
            continue
        match = locate_region(regions,item,placements)
        pairs = [x for x in blocks if x['p'] and dist(x['p'],point)<=TOL_MM]
        texts = [x for x in labels if x['p'] and dist(x['p'],point)<=TOL_MM]
        walls = [model.get(wall,{}) for model in (source,audit.model)]
        if (not match or len(pairs)!=1 or len(texts)!=1 or texts[0]['handle']!=h
                or texts[0]['code']!=code or pairs[0]['handle'] in used
                or any(w.get('type')!='TDbWall' or not _ends(w)
                       or LineString(_ends(w)).distance(Point(point))>TOL_MM for w in walls)):
            unresolved.append(h)
            continue
        region,method = match
        used.add(pairs[0]['handle'])
        groups[region,code].append(dict(label=h,block=pairs[0]['handle'],wall=wall,
                                       method=method,layout=item['layout'],point=point))
    items = {}
    for (zone,code),n in wanted.items():
        key = zone+'/'+code
        group = groups[zone,code]
        # No merging of multiple symbols based on a shared PD code alone.
        unique = n==1 and len(group)==1
        items[key] = dict(region=zone,code=code,expected=n,objects=group,
                          representative=group[0]['label'] if unique else None)
        if not unique:
            unresolved.append(key)
    unresolved.extend(x['handle'] for x in blocks if x['handle'] not in used)
    unresolved.extend(x['handle'] for x in labels if x['handle'] not in leaders)
    unresolved.extend(str(x.get('object')) for x in issues)
    unresolved.extend(str(x) for x in evidence.get('unresolved',[]))
    if not items:
        return
    report(rows,emit,'B07','wet-area-index-candidates',dict(groups=items,issues=issues),items,[],unresolved,
           '按冻结厨卫分区、孔类、宿主墙和同位原生引注逐项登记索引候选。多孔不凭同号合并。未核其他专业节点或符号排版。')
    if 'detailHints' not in inp:
        return
    sheets = (depth.get('titleAndArea') or {}).get('sheets') or []
    titles = {s['layout']:s.get('drawingTitle') for s in sheets if s.get('layout') in audit.paper}
    clues = {name:sorted(h for h,obj in model.items()
                         if obj.get('visibleForPlot') is not False and
                         any(re.search('详见|详图|节点|索引',v) for v in values(obj)))
             for name,model in [('source',source),('reopened',audit.model)]}
    # Include paper callouts, without turning the fixed structural note into a PD detail.
    clues['paper']=sorted({layout+'/'+str(obj.get('handle','?')) for layout,page in audit.paper.items()
        for obj in list(page.get('blocks',[]))+list(page.get('texts',[]))
        if obj.get('visibleForPlot',True) and any(re.search(r'详图|节点|索引|详见(?!结构说明)',v)
            for v in values(obj))})
    result = dict(sheets=titles,decisionHints=inp['detailHints'],textHints=clues,
                  references={k:dict(candidate=x['representative'],targetSheet=None,detailNumber=None)
                              for k,x in items.items()},written=False)
    note = ('存在详图线索，需核对其适用对象。' if inp['detailHints'] or any(clues.values()) else
            '在已查图幅和冻结资料中未识别出厨卫留洞对应的详图目标。')
    # A repeated PD code is a hole designation, never a duplicate detail number.
    unbound=[k for k,x in items.items() if not x.get('representative')]
    hints=bool(inp['detailHints'] or any(clues.values()))
    complete=bool(sheets and len(titles)==len(sheets) and all(titles.values())
                  and not issues and not unresolved and not unbound)
    result.update(optional=True,coverageVerified=complete,hasTargetClues=hints,
                  lookupOnly=True,blocking=False,missingRepresentatives=unbound)
    pending=[] if complete and not hints else list(items)
    report(rows,emit,'B08','unbound-detail-references',result,items,[],pending,
           note+'已登记缺项。未提供索引时只核查资料范围，未验目标图内编号唯一性，不新增放行条件。')


def check_section_index(rows,audit,source,emit):
    if 'B06' in rows:
        check_section(rows,audit,source,emit)
    if 'B07' in rows and 'B08' in rows:
        check_indexes(rows,audit,source,emit)
