"""Check existing straight windows without deriving sill details or finished faces."""
from math import dist, isclose
import re

from shapely.geometry import LineString
from p0_axes import _ends, TOL_MM
from p0_openings import opening_spans
from rule_axis_scope import report
from rule_geometry import straight
from rule_observations import values
from rule_sheet_evidence import measurement, coincident_faces


def near(x, y):
    return x is not None and y is not None and isclose(x, y, rel_tol=0, abs_tol=TOL_MM)


def finish_references(document):
    """Hints are not an adopted thickness, even if they contain a number."""
    pattern = re.compile(r'饰面|保温|外粉刷|抹灰|外墙面层|滴水|finish|cladding|insulation|renderThickness', re.I)
    return [key for key,value in document.items() if pattern.search(str(key)) or pattern.search(str(value))]


def source_notes(source, reopened, excluded):
    notes, finishes = {}, []
    for h,row in source.items():
        if h in excluded or row.get('type') not in ('TDbText','AcDbText','AcDbMText'):
            continue
        text = ''.join(values(row)).strip()
        if finish_references({'text':text}):
            finishes.append(h)
        match = re.fullmatch(r'(.{0,36}窗台高(?:度)?)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?', text, re.I)
        if match:
            notes[h] = dict(text=text, valueMM=float(match[2]),
                            retained=''.join(values(reopened.get(h,{}))).strip()==text)
    return notes, finishes


def profile(row, wall):
    """Read a native plan symbol with two jambs, wall faces and inner frame lines."""
    if row.get('type') != 'TDbOpening' or wall.get('type') != 'TDbWall':
        return None
    spans = opening_spans(row)
    ends = _ends(wall)
    if len(spans)!=1 or not ends:
        return None
    segment = spans[0]
    run = straight(*segment.coords)
    if not run or not LineString(ends).buffer(TOL_MM).covers(segment):
        return None
    i,c,lo,hi = run
    half = wall.get('wallLeft')
    if (not half or half <= 0 or not near(half,wall.get('wallRight'))
            or not near(2*half,wall.get('wallTotalWidth'))):
        return None
    offsets, jambs = [], []
    for part in row.get('parts',[]):
        if not part.get('visibleForPlot',True) or part.get('kind')=='text':
            continue
        edge = straight(part.get('a'),part.get('b')) if part.get('kind')=='line' else None
        if not edge:
            return None
        j,pos,a,b = edge
        if j==i and near(a,lo) and near(b,hi):
            offsets.append(pos-c)
        elif j!=i and near(a,c-half) and near(b,c+half):
            jambs.append(pos)
        else:
            return None
    offsets.sort()
    if (len(jambs)!=2 or not near(min(jambs),lo) or not near(max(jambs),hi)
            or len(offsets)<4 or not near(offsets[0],-half) or not near(offsets[-1],half)
            or any(v-u <= TOL_MM for u,v in zip(offsets,offsets[1:]))):
        return None
    return dict(along=i, axis=c, ends=[lo,hi], spanMM=hi-lo, offsetsMM=offsets,
                sillMM=row.get('openingWinSill'), wallBase=wall.get('wallBase'))


def profile_kept(a,b):
    if not a or not b or a['along']!=b['along']:
        return False
    def vector(p):
        return [p['axis'],*p['ends'],p['wallBase'],p['sillMM'],*p['offsetsMM']]
    left,right = vector(a),vector(b)
    return len(left)==len(right) and all(near(x,y) for x,y in zip(left,right))


def face_for(p,shape):
    """Use the actual wall edge, including the returns of recessed facades."""
    i = p['along']
    def edge(offset):
        pts = [(v,p['axis']+offset) for v in p['ends']]
        return LineString(pts if i==0 else [q[::-1] for q in pts])
    if not shape['axis'].boundary.buffer(TOL_MM).covers(edge(0)):
        return None
    offsets = p['offsetsMM']
    outside = [off for off in (offsets[0],offsets[-1])
               if shape['face'].boundary.buffer(TOL_MM).covers(edge(off))]
    if len(outside)!=1:
        return None
    off = outside[0]
    return dict(side=(('south','north'),('west','east'))[i][int(off>0)],
                bodyEdge=list(edge(off).coords), offsetMM=off, finishEdge=None,
                projectionMM=None, dripDistanceMM=None)


def dimension_hits(profile, floor, side, candidates):
    """A projected tier may be offset. Both jamb stations must be adjacent in the same chain."""
    i = profile['along']
    hits = []
    for h,chain,obj in candidates:
        if str(chain.get('floor')) != floor or chain.get('side') != side:
            continue
        parts = obj.get('dimensionSegments') or []
        points = (obj.get('grips') or [])[2:len(parts)+3]
        if len(points) != len(parts)+1 or obj.get('type')!='TDbDimension2':
            continue
        for j,(a,b) in enumerate(zip(points, points[1:])):
            if not all(near(x,y) for x,y in zip(sorted([a[i],b[i]]),profile['ends'])):
                continue
            seg = parts[j]
            text = ''.join(str(t.get('value','')) for t in seg.get('textParts',[])
                           if t.get('visibleForPlot',True)).strip()
            shown = float(text) if re.fullmatch(r'\d+(?:\.\d+)?',text) else None
            hits.append(dict(chain=h, segmentIndex=j, stations=[a[:2],b[:2]], text=text,
                             measuredMM=seg.get('measurement'), displayedMM=shown,
                             originalText=not seg.get('textOverride'),
                             linked=seg.get('chainHandle')==h and seg.get('segIndex')==j,
                             chainOK=bool(chain.get('stationMatch') and not chain.get('styleError'))))
    return hits


def check_windows(rows,audit,source,shapes,links,emit):
    hosts = measurement(rows,'NC03','opening-host-and-sill')
    roles = measurement(rows,'O04','opening-category-prefix').get('openings',{})
    native = measurement(rows,'T02','public-opening-readback')
    if not native or not hosts or not roles:
        return
    notes,finish_hints = source_notes(source,audit.raw,audit.ref)
    sill_notes = sorted({r['valueMM'] for r in notes.values()})
    declared = audit.label_inputs.get('finishReferences')
    actual = measurement(rows,'D05','dimension-opening')
    dims = [(h,d,audit.model[h]) for h,d in actual.items() if d.get('role')=='opening'
            and h in audit.model and links.get(d.get('key'))==h]
    floors = {f['view']:str(f['floor']) for f in audit.guard.get('floors',[])}
    approved = {r['handle']:r.get('expected') or {} for r in audit.guard.get('changes',[])
                if r.get('approved') is True and r.get('operation')=='modify'}
    kept, spans, chains, bodies = {}, {}, {}, {}
    invalid, wrong_width, wrong_measurement = [], [], []
    unresolved, ambiguous, no_edge, no_measurement = [], [], [], []
    for cap in audit.b.get('captions',[]):
        h = cap['handle']
        if cap.get('kind')!='window' or h not in native:
            continue
        evidence = native[h]
        before,after = evidence.get('sourceList') or {}, evidence.get('relabelledList') or {}
        # Combined units and unclassified portions must never acquire a whole-window sill.
        if before.get('kind')!='窗' or after.get('kind')!='窗':
            continue
        floor = floors.get(cap.get('view'))
        role = roles.get(h,{}).get('side')
        support = hosts.get(h,{})
        walls = list(support.get('hosts') or {})
        meta = dict(floor=floor, number=cap.get('number'), location=role, hosts=walls)
        kept[h] = meta
        if len(walls)!=1 or floor not in shapes or role not in ('interior','exterior'):
            unresolved.append(h)
            continue
        wall = walls[0]
        old = profile(source.get(h,{}),source.get(wall,{}))
        new = profile(audit.model.get(h,{}),audit.model.get(wall,{}))
        meta.update(source=old, reopened=new, profileKept=profile_kept(old,new))
        if not old or not new or not evidence.get('sourceMatch') or not evidence.get('finalMatch'):
            unresolved.append(h)
            continue
        meta['matchesCommonNote'] = near(new['sillMM'],sill_notes[0]) if len(sill_notes)==1 else None
        has_change = bool(set(approved.get(h,{}))-{'openingHeight'}) or wall in approved
        if not meta['profileKept']:
            if has_change or old['wallBase'] is None or new['wallBase'] is None:
                unresolved.append(h)
            else:
                invalid.append(h)
        if old['sillMM'] is None or new['sillMM'] is None or new['sillMM']<=0 or new['wallBase'] is None:
            unresolved.append(h)
            continue
        width = new['spanMM']
        spans[h] = dict(floor=floor, number=cap['number'], location=role, wall=wall,
                        stations=new['ends'], baseLengthMM=width, listedMM=after['widthMM'],
                        hostSpanMM=support.get('actualSpan'), finalLengthMM=None)
        if not near(width,after['widthMM']) or not near(width,support.get('actualSpan')):
            (ambiguous if has_change else wrong_width).append(h)
        if role!='exterior':
            continue
        first,last = shapes[floor]
        baseline,observed = face_for(old,first),face_for(new,last)
        if (not baseline or not observed or baseline['side']!=observed['side']
                or wall not in first['walls'] or wall not in last['walls']
                or not coincident_faces(first['face'],last['face']) or not meta['profileKept']):
            no_edge.append(h)
            continue
        bodies[h] = dict(floor=floor, number=cap['number'], wall=wall, source=baseline,
                         reopened=observed, hostThicknessMM=support['hosts'][wall])
        side = observed['side']
        hits = dimension_hits(new,floor,side,dims)
        chains[h] = dict(floor=floor, number=cap['number'], side=side,
                         spanMM=width, axis=new['axis'], matches=hits)
        if len(hits)!=1:
            no_measurement.append(h)
            continue
        item = hits[0]
        if (not item['linked'] or not item['chainOK'] or not item['originalText']
                or item['displayedMM'] is None or item['measuredMM'] is None):
            no_measurement.append(h)
        elif not near(width,item['measuredMM']) or not near(width,item['displayedMM']):
            wrong_measurement.append(h)

    if kept:
        report(rows,emit,'C12','window-profile-retention',dict(windows=kept,sourceNotes=notes),
               kept,invalid,unresolved,
               '逐樘核直窗两端、宿主墙底、墙边及框线偏移和离地。旁注只作来源记录，未核独立内外窗台构造。')
    if spans:
        report(rows,emit,'C13','sill-width-baselines',spans,spans,wrong_width,ambiguous+unresolved,
               '只核有唯一宿主和公开窗类型的窗洞基准长度。未确定端部增减、进深、材料及最终成品长度。')
    if chains:
        report(rows,emit,'C14','reusable-opening-stations',chains,chains,wrong_measurement,
               no_measurement+no_edge,
               '按同层同侧的相邻实际测站、原生测值和显示文字核外窗洞宽复用条件。内窗不加室内尺寸，节点尺寸及索引另核。')
    if bodies:
        report(rows,emit,'C17','exterior-wall-body-edges',bodies,bodies,[],no_edge,
               '按源图和重开主体外轮廓定位窗洞处墙体本体外边，未将本体边用作最终完成面。未验滴水及外挑尺寸。')
    expected={c['handle'] for c in audit.b.get('captions',[]) if c.get('kind')=='window'
              and roles.get(c['handle'],{}).get('side')=='exterior'}|set(bodies)
    if expected and declared is not None:
        reason = ('已见饰面相关资料，需核对分区及厚度与各窗段的对应。' if declared or finish_hints
                  else '冻结资料和源图文字未检出可用的饰面、保温厚度及分区。')
        zones={h:dict(wall=bodies[h]['wall'],side=bodies[h]['reopened']['side'],
                      bodyWidthMM=bodies[h]['hostThicknessMM'],finishOffsetMM=None,
                      decision='finish-zones') if h in bodies else dict(decision='geometry-review')
               for h in sorted(expected)}
        report(rows,emit,'C18','unbound-wall-finishes',
               dict(exteriorWindows=sorted(expected),sourceHints=finish_hints,decisionHints=declared,
                    finishOffsetsMM=None,linkedEdges='C17',byWindow=zones),expected,[],list(expected),
               reason+'逐窗登记本体墙和朝向，未核回本体边的先核几何，未采用零厚度。')
