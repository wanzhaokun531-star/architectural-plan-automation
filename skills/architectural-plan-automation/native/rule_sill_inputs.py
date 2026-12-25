"""Check separate native door/window spans and register missing sill design inputs."""
from collections import defaultdict
from math import dist
import re

from shapely.geometry import LineString

from p0_axes import TOL_MM, _ends
from p0_openings import _kind, opening_spans
from plan_runtime_identity import digest, read
from rule_axis_scope import report, wall_sets
from rule_geometry import straight
from rule_observations import values
from rule_sheet_evidence import measurement
from rule_window_details import near


def survey_kinds(audit,directory,proofs):
    """Cross-check component graphics independently of LIST and the opening caption."""
    if not audit.b.get('sourceSurvey') or not audit.p0.get('surveySHA256'):
        return {}
    path = directory/audit.b['sourceSurvey']
    receipt = path.parent/'receipt.json'
    if not path.is_file() or not receipt.is_file():
        return {}
    sha,receipt_sha = digest(path),digest(receipt)
    if sha!=audit.p0['surveySHA256'] or receipt_sha!=audit.guard.get('surveyReceiptSHA256'):
        raise ValueError('门窗分段复核所用原生测读与本单不符')
    rec = read(receipt)
    if (rec.get('mode')!='survey' or rec.get('sourceSHA256')!=audit.guard.get('rootSourceSHA256')
            or rec.get('products',{}).get(path.name)!=audit.p0['surveySHA256']):
        raise ValueError('门窗测读回执未绑定本次原图')
    proofs[str(path)] = sha
    proofs[str(receipt)] = receipt_sha
    return {obj['handle']:_kind(dict(geometry=obj.get('geometry'))) for obj in read(path)['objects']
            if obj.get('type')=='TDbOpening' and obj.get('handle')}


def wall_span(obj,wall):
    if obj.get('type')!='TDbOpening' or wall.get('type')!='TDbWall':
        return None
    pair = _ends(wall)
    spans = opening_spans(obj)
    if not pair or len(spans)!=1 or not straight(*pair):
        return None
    run = straight(*spans[0].coords)
    if not run or not LineString(pair).buffer(TOL_MM).covers(spans[0]):
        return None
    i,c,lo,hi = run
    if not near(obj.get('openingWidth'),hi-lo):
        return None
    return dict(along=i,axis=c,span=[lo,hi])


def separate_gap(a,b):
    if not a or not b or a['along']!=b['along'] or not near(a['axis'],b['axis']):
        return None
    left,right = sorted([a['span'],b['span']])
    return right[0]-left[1]


def matches_kind(native,role,kind):
    name = {'door':'门','window':'窗'}.get(kind)
    return bool(name and role.get('kind')==kind and native.get('sourceMatch') and native.get('finalMatch')
                and all((native.get(key) or {}).get('kind')==name for key in ('sourceList','relabelledList')))


def check_pairs(rows,audit,source,roles,native,graphics,emit):
    """Only the negative case of separated openings on one confirmed wall is covered."""
    hosts = measurement(rows,'NC03','opening-host-and-sill')
    floors = {h:f for f,handles in wall_sets(audit.b)[0].items() for h in handles}
    groups = defaultdict(list)
    for h,e in hosts.items():
        for w in e.get('hosts',{}):
            if w in floors:
                groups[w].append(h)
    checks, pending = {}, []
    for w,handles in groups.items():
        if not {'door','window'}<={roles.get(h,{}).get('kind') for h in handles}:
            continue
        item = dict(floor=floors[w],members={},classification='unresolved')
        checks[w] = item
        for h in handles:
            old = wall_span(source.get(h,{}),source.get(w,{}))
            new = wall_span(audit.raw.get(h,{}),audit.raw.get(w,{}))
            facts = native.get(h,{})
            kind = graphics.get(h)
            role = roles.get(h,{})
            item['members'][h] = dict(graphicKind=kind,source=old,reopened=new,number=role.get('actual'),
                                       originalList=facts.get('sourceList'),finalList=facts.get('relabelledList'))
            if (len(hosts[h]['hosts'])!=1 or not hosts[h].get('spanMatches')
                    or not matches_kind(facts,role,kind) or not old or not new
                    or old['along']!=new['along'] or not near(old['axis'],new['axis'])
                    or any(not near(x,y) for x,y in zip(old['span'],new['span']))):
                pending.append(w)
        if len(handles)!=2 or w in pending:
            pending.append(w)
            continue
        a,b = item['members'].values()
        before,after = [separate_gap(a[k],b[k]) for k in ('source','reopened')]
        item.update(sourceGapMM=before,reopenedGapMM=after)
        if not near(before,after) or after<=TOL_MM:
            pending.append(w)
            continue
        item['classification'] = 'separate-native-spans'
    if checks:
        report(rows,emit,'NC01','mixed-wall-native-spans',checks,checks,[],pending,
               '仅核同墙一门一窗分段。对照源图内部图元、两次公开 LIST、宿主和洞端，接触或重叠留待核对。未验证实际门联窗正例及重建。')


_HINTS = re.compile(r'开启方式|平开窗|推拉窗|悬窗|固定窗|窗型|窗扇|窗框|窗台板|窗台坡|窗台节点|窗台做法|滴水|'
                    r'sillSlope|sillDetail|dripEdge|windowType|openingMode|windowDetail',re.I)


def sill_hints(document):
    return sorted(k for k,v in document.items() if v and (_HINTS.search(k) or _HINTS.search(str(v))))


def outward(profile,edge,shape):
    """Measure symbol line to body edge only. Neither endpoint is a finished sill datum."""
    if not profile or not edge or not shape:
        return None
    i = profile['along']
    j = 1-i
    off = edge['offsetMM']
    offsets = profile['offsetsMM']
    if len(offsets)!=4 or off==0 or not near(off,offsets[-1 if off>0 else 0]):
        return None
    sign = 1 if off>0 else -1
    normal = [0,0]
    normal[j] = sign
    c = profile['axis']
    inner = offsets[2 if sign>0 else 1]
    def segment(delta):
        return [[v,c+delta] if i==0 else [c+delta,v] for v in profile['ends']]
    face,frame = segment(off),segment(inner)
    wall = shape['face']
    if (sign*(off-inner)<=TOL_MM or not wall.contains(LineString(frame))
            or not wall.boundary.buffer(TOL_MM).covers(LineString(face))
            or LineString(face).hausdorff_distance(LineString(edge['bodyEdge']))>TOL_MM
            or edge.get('side')!=(('south','north'),('west','east'))[i][int(sign>0)]):
        return None
    beyond = LineString([[x+2*TOL_MM*d for x,d in zip(p,normal)] for p in face])
    if wall.intersects(beyond):
        return None
    return dict(outwardNormal=normal,outerSymbolLine=frame,wallBodyEdge=face,
                symbolToBodyMM=dist(frame[0],face[0]))


def check_sill_inputs(rows,audit,source,shapes,emit):
    inputs = getattr(audit,'label_inputs',{}) or {}
    graphics = inputs.get('openingGraphics') or {}
    roles = measurement(rows,'O04','opening-category-prefix').get('openings',{})
    native = measurement(rows,'T02','public-opening-readback')
    if 'NC01' in rows and graphics and roles and native:
        check_pairs(rows,audit,source,roles,native,graphics,emit)
    windows = measurement(rows,'C12','window-profile-retention').get('windows',{})
    bodies = measurement(rows,'C17','exterior-wall-body-edges')
    sources = measurement(rows,'O09','opening-source-link')
    windows=dict(windows)
    for cap in audit.b.get('captions',[]):
        if cap.get('kind')=='window' and cap.get('handle'):
            h=cap['handle']
            windows.setdefault(h,dict(floor=cap.get('view'),number=cap.get('number'),
                                      location=roles.get(h,{}).get('side')))
    if not windows or 'sillHints' not in inputs:
        return
    notes = {}
    for phase,model in [('source',source),('reopened',audit.raw)]:
        notes[phase] = {h:txt for h,obj in model.items() if h not in audit.ref
                        and obj.get('type') in ('TDbText','AcDbText','AcDbMText')
                        and obj.get('visibleForPlot') is not False
                        and _HINTS.search(txt:=''.join(values(obj)))}
    details,slopes = {},{}
    for h,record in windows.items():
        f = record.get('floor')
        fact = native.get(h,{})
        link = sources.get(h,{})
        item = dict(floor=f,number=record.get('number'),side=record.get('location'),
                    graphicKind=graphics.get(h),sourceList=fact.get('sourceList'),
                    writeList=fact.get('relabelledList'),sourceBasis=link.get('basis'),
                    openingMode=None,detail=None)
        assigned=inputs.get('windowAssignments',{}).get(h) or {}
        item.update(assignmentSource=assigned.get('reference'),geometryVerified=False,
                    decision='geometry-review')
        details[h] = item
        if record.get('location')=='exterior':
            slopes[h] = dict(floor=f,number=item['number'],frameLevelMM=None,
                             effectiveRunMM=None,slope=None,outerLevelMM=None,dripDetail=None,
                             needs='核对窗型、宿主及源图和重开本体外边')
        if (graphics.get(h)!='window' or not matches_kind(fact,roles.get(h,{}),'window')
                or not record.get('profileKept') or not link.get('linked') or not link.get('matches')
                or item['number']!=link.get('label') or not record.get('reopened')):
            item['needs'] = '复核实际窗型、洞口参数与原生图形'
            continue
        current = audit.raw.get(h,{})
        dims = [current.get(k) for k in ('openingWidth','openingHeight')]
        if (link.get('actual')!=dims or link.get('expected')!=dims
                or not near(item['writeList'].get('sillMM'),current.get('openingWinSill'))):
            item['needs'] = '核对最终窗宽高、离地与采用依据'
            continue
        item.update(sizeMM=dims,nativeSillMM=current['openingWinSill'],geometryVerified=True,
                    heightChanged=not near(item['sourceList'].get('heightMM'),dims[1]),
                    decision='opening-mode-and-node',
                    needs='按项目窗型和开启方式绑定节点，另核框台交接、接缝、搭接、排水预留及窗扇间隙')
        if h not in slopes or h not in bodies or f not in shapes:
            continue
        edge = bodies[h]
        if record.get('hosts')!=[edge.get('wall')] or edge.get('floor')!=f:
            continue
        old,new = [outward(record.get(k),edge.get(k),shape)
                   for k,shape in zip(('source','reopened'),shapes[f])]
        if (not old or not new or old['outwardNormal']!=new['outwardNormal']
                or any(dist(p,q)>TOL_MM for k in ('outerSymbolLine','wallBodyEdge')
                       for p,q in zip(old[k],new[k]))):
            continue
        slopes[h].update(source=old,reopened=new,side=edge['reopened']['side'],wall=edge['wall'],
                         needs='靠框侧设计标高、有效坡段、用户坡率及滴水节点须独立核定')
    for h,item in slopes.items():
        item['decision']='slope-and-drip' if item.get('wall') else 'geometry-review'
    hints = inputs['sillHints']
    if details and 'C15' in rows:
        summary = '有构造线索需逐樘绑定。' if hints or any(notes.values()) else '未识别出逐樘开启方式及适用节点。'
        report(rows,emit,'C15','sill-detail-inputs',dict(windows=details,decisionHints=hints,textHints=notes),
               details,[],list(details),summary+'按原生门窗资料登记，未从编号、平面线型或窗高推定窗扇做法。')
    if slopes and 'C16' in rows:
        report(rows,emit,'C16','exterior-sill-orientation',slopes,slopes,[],list(slopes),
               '按原图与重开轮廓核外窗朝外方向。图示框线至墙体本体边的距离不作有效坡长，原生离地不作靠框侧设计标高。坡率及滴水节点待核。')
