"""Source-bound axis and perimeter observations. Never changes source objects or design."""
from collections import Counter, defaultdict
from math import dist

from p0_axes import _ends, _registration, _mapped, TOL_MM
from rule_geometry import straight, walls_in
from rule_observations import values as positions


def xy(p):
    return tuple(round(v, 5) for v in p[:2])


def in_view(point, floors):
    hits = []
    for f in floors:
        if f.get('bounds'):
            lo, hi = f['bounds']
            if all(lo[i] <= point[i] <= hi[i] for i in (0, 1)):
                hits.append(f.get('view'))
    return hits[0] if len(hits) == 1 else None


def inventory(source, reference, floors):
    """Layer names select candidates only. Include non-plotting roots."""
    result = {}
    for h, obj in source.items():
        if h in reference:
            continue
        row = {**obj, **(obj.get('geometry') or {})}
        kind = row.get('type')
        if kind != 'TDbAxisLabelSet' and row.get('layer','').upper() not in ('A-AXIS','A-DOTE','DOTE'):
            continue
        vertices = row.get('vertices') or row.get('grips') or []
        pts = [list(xy(p)) for p in vertices]
        role = ('native-label' if kind == 'TDbAxisLabelSet' else
                'closed-contour' if kind == 'AcDbPolyline' and row.get('closed') else 'unresolved')
        result[h] = dict(type=kind, role=role, layer=row.get('layer'), points=pts,
                         view=in_view(pts[0], floors) if pts else None,
                         visible=row.get('visibleForPlot'), numbers=positions(row))
    return result


def wall_sets(basis):
    heights = basis.get('wallHeights') or {}
    excluded = {x['handle']: x for x in heights.get('excludedWalls', [])}
    floors = {str(f['floor']): [r['handle'] for r in f.get('walls', []) if r['handle'] not in excluded]
              for f in heights.get('floors', [])}
    return floors, excluded


def controls(source, handles):
    points = {}
    for h in sorted(handles):
        wall = source.get(h, {})
        if wall.get('type') == 'TDbWall':
            for end, p in zip(('start','end'), _ends(wall) or ()):
                points.setdefault(xy(p), (h, end))
    return points


def noncollinear(points):
    points = list(dict.fromkeys(tuple(p) for p in points))
    if len(points) < 3:
        return False
    a, b, *rest = points
    return any(abs((b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])) > 1 for p in rest)


def translation(ref, here):
    # Only orthogonal translation candidates; never use label text or sheet bounds.
    if not ref or not here or len(ref)*len(here) > 250000:
        return None
    votes = Counter(xy((x-u,y-v)) for x,y in ref for u,v in here)
    best = votes.most_common(2)
    if best[0][1] < 3 or (len(best)>1 and best[1][1] == best[0][1]):
        return None
    (dx,dy), _ = best[0]
    anchors = []
    for p, (h,end) in sorted(here.items()):
        q = xy((p[0]+dx,p[1]+dy))
        if q in ref:
            anchors.append(dict(id=str(len(anchors)), handle=h, end=end, common=list(q),
                                referenceHandle=ref[q][0], referenceEnd=ref[q][1]))
    if not noncollinear([a['common'] for a in anchors]):
        return None
    return dict(toCommon=[1,0,0,1,dx,dy], anchors=anchors, evidenceRef='source-wall-translation')


def freeze_scope(source, guard, basis, registrations=None):
    floors, _ = wall_sets(basis)
    controls_by_floor = {k: controls(source, ids) for k,ids in floors.items()}
    reference = next(iter(controls_by_floor.values()), {})
    registered = {}
    for floor, points in controls_by_floor.items():
        reg = registrations.get(floor) if registrations else translation(reference, points)
        if reg:
            registered[floor] = reg
    expected = {x['key']:dict(number=str(x['number']),view=x.get('view'),anchor=x.get('anchor'),
                              foldAt=x.get('foldAt')) for x in basis.get('axes',[]) if x.get('key')}
    return dict(expected=expected, original=inventory(source, set(guard['referenceHandles']), guard['floors']),
                registration=registered, mode='explicit' if registrations else 'translation-candidate',
                referenceFloor=next(iter(floors), None))


def report(rows, emit, key, name, measured, objects, errors, pending, reason):
    if rows[key]['status'] in ('paused','retired'):
        return
    emit(key, name, measured, sorted(set(errors)), reason, objects=objects)
    rec = rows[key]
    if pending or errors:
        rec['reviewObjects'] = sorted(set(pending + errors))
    if pending and rec['status'] != 'failed':
        rec.update(status='pending', reason=reason+' 见逐对象待核记录。')


def registrations(scope, source, reopened, floors):
    valid = {}
    notes = {}
    for floor, handles in floors.items():
        r = scope['registration'].get(floor)
        if not r:
            notes[floor] = '缺唯一非共线墙端配准依据'
            continue
        try:
            if not all(x['handle'] in handles for x in r['anchors']):
                raise ValueError('控制墙不在本层')
            transform, points = _registration(r, source, set())
            _, actual = _registration(r, reopened, set())
            if not noncollinear(list(points.values())):
                raise ValueError('共同点共线')
            if scope['mode'] == 'translation-candidate':
                for x in r['anchors']:
                    h = x['referenceHandle']
                    if h not in floors[scope['referenceFloor']]:
                        raise ValueError('控制点未绑定参考层')
                    for model in (source, reopened):
                        pair = _ends(model.get(h, {}))
                        if not pair or dist(pair[x['referenceEnd']=='end'], x['common']) > TOL_MM:
                            raise ValueError('参考层控制点不符')
            valid[floor] = transform
            notes[floor] = dict(transform=transform, anchors=r['anchors'], measured=actual)
        except (KeyError, ValueError, TypeError) as exc:
            notes[floor] = str(exc)
    return valid, notes


def axis_instances(audit, links):
    lines = {h:r['vertices'] for h,r in audit.model.items() if r.get('layer')=='A-DOTE'
             and r['type']=='AcDbLine' and len(r.get('vertices',[]))==2}
    instances, bad, unclear = {}, [], []
    floors = audit.guard['floors']
    for axis in audit.b.get('axes',[]):
        key = axis['key']
        h = links.get(key)
        row = audit.model.get(h, {})
        grips = row.get('grips') or []
        if not h:
            unclear.append(key)
            continue
        if row.get('type') != 'TDbAxisLabelSet' or not grips or not axis.get('anchor'):
            bad.append(h)
            continue
        anchor = grips[0][:2]
        leader = None
        if axis.get('foldAt'):
            # For a folded label the native grip is the bend, not the axis end.
            if dist(anchor,axis['foldAt'][:2])>TOL_MM:
                bad.append(h)
                continue
            legs = [(k,q[:2]) for k,r in audit.model.items()
                    if r.get('layer')=='A-AXIS' and r.get('type')=='AcDbLine'
                    and len(r.get('vertices',[]))==2
                    for p,q in (r['vertices'],r['vertices'][::-1])
                    if dist(p[:2],anchor)<=TOL_MM and dist(q[:2],axis['anchor'][:2])<=TOL_MM]
            if len(legs)!=1:
                bad.append(h)
                continue
            leader,anchor = legs[0]
        matches = [k for k,pts in lines.items() if any(dist(anchor,p[:2])<=TOL_MM for p in pts)]
        view = in_view(anchor, floors)
        numbers = positions(row)
        if (h in instances or dist(anchor,axis['anchor'][:2])>TOL_MM or
                numbers != [str(axis['number'])] or (view is not None and view != axis.get('view'))):
            bad.append(h)
        if len(matches)!=1 or view is None or len(numbers)!=1:
            unclear.append(h)
            continue
        line = lines[matches[0]]
        instances[h] = dict(view=view, label=numbers[0], key=key, line=matches[0],
                            anchor=anchor, segment=line, leader=leader)
    return instances, bad, unclear


def occupancy(rows, audit, source, scope, instances, bad, unclear, emit):
    current = inventory(source, audit.ref, audit.guard['floors'])
    walls = walls_in(source)
    floor_walls, excluded = wall_sets(audit.b)
    views = {x.get('view'):str(x.get('floor')) for x in audit.guard['floors']}
    ledger = audit.account.get('ledger',{})
    seen = set(instances)|set(unclear)|set(bad)
    extra = sorted(h for h,r in audit.raw.items() if h not in audit.ref and h not in seen
                   and r['type']=='TDbAxisLabelSet')
    pending = list(unclear)
    errors = list(bad)
    for h,x in instances.items():
        expected = scope['expected'].get(x['key'])
        if not expected or expected['number']!=x['label'] or expected['view']!=x['view']:
            errors.append(h)
        run = straight(*x['segment'])
        if run:
            j,c,lo,hi = run
            matches = {k for k,(i,d,u,v) in walls.items() if i==j and abs(d-c)<=TOL_MM
                       and min(hi,v)-max(lo,u)>TOL_MM}
            x['sourceWalls'] = sorted(matches.intersection(floor_walls.get(views[x['view']],[])))
            x['excludedWalls'] = sorted(matches.intersection(excluded))
            if not x['sourceWalls'] and x['excludedWalls']:
                pending.append(h)
    for h in extra:
        (errors if h in audit.account.get('created',{}) else pending).append(h)
    old = {}
    for h,x in current.items():
        actual = audit.raw.get(h, {})
        action = ledger.get(h,{}).get('operation')
        targets = ledger.get(h,{}).get('replacements',[])
        old[h] = dict(x, operation=action, kept=bool(actual), replacements=targets)
        if x['role']=='closed-contour':
            if action=='keep' and (not actual.get('closed') or
                    [list(xy(p)) for p in actual.get('vertices',[])]!=x['points']):
                errors.append(h)
        elif x['role']=='native-label' and action=='retire' and not actual and len(targets)==1:
            new = instances.get(targets[0])
            if not new or not x['points'] or dist(x['points'][0],new['anchor'])>TOL_MM:
                pending.append(h)
        else:
            pending.append(h)
    if audit.guard.get('axisScope'):
        frozen = scope['original']
        for h in set(frozen)|set(current):
            if h not in frozen or h not in current or any(frozen[h][k]!=current[h][k]
                    for k in ('type','layer','role','view','points')):
                pending.append(h)
    seen.update(r['leader'] for r in instances.values() if r['leader'])
    report(rows,emit,'A26','axis-source-occupancy',
           dict(original=old, instances=instances, unmatched=extra, pending=sorted(set(pending)),
                frozenBeforeWrite=bool(audit.guard.get('axisScope'))),
           set(current)|seen|set(extra),errors,pending,
           '核源根对象、去向和原生新轴端，闭合轮廓仅核保留。嵌套及未确权旧号不推定释放。')


def registry(rows, audit, source, scope, instances, bad, unclear, emit):
    floors, _ = wall_sets(audit.b)
    if not floors:
        return
    transforms, notes = registrations(scope, source, audit.raw, floors)
    views = {f['view']: f for f in audit.guard['floors'] if 'view' in f}
    pending = list(unclear) + sorted(set(floors)-set(transforms))
    errors = list(bad)
    groups = defaultdict(list)
    for h,x in instances.items():
        f = views[x['view']]
        floor = str(f.get('floor'))
        if floor not in transforms:
            pending.append(h)
            continue
        a,b = [_mapped(p,transforms[floor]) for p in x['segment']]
        run = straight(a,b)
        if not run:
            pending.append(h)
            continue
        j,c,_,_ = run
        group = (str(f.get('building','')),str(f.get('partition','')),1-j)
        groups[group].append((c,x['label'],h,floor))
    table = []
    for (building,partition,coord), observations in sorted(groups.items()):
        axes = []
        numbers = {}
        for c,label,h,floor in sorted(observations):
            if not axes or c-axes[-1]['coordinate']>TOL_MM:
                axes.append(dict(coordinate=c, number=label, members=[], building=building,
                                 partition=partition, direction='X' if coord==0 else 'Y'))
            entry = axes[-1]
            entry['members'].append(dict(handle=h,floor=floor,number=label))
            prior = numbers.setdefault(label,entry)
            if label!=entry['number'] or prior is not entry:
                # An inferred translation cannot authorize redesign or renumbering.
                target = pending if scope['mode']=='translation-candidate' else errors
                target.extend(m['handle'] for a in (entry,prior) for m in a['members'])
        previous = None
        for entry in axes:
            label = entry['number']
            order = (int(label) if coord==0 and label.isdecimal() else
                     ord(label) if coord==1 and len(label)==1 and 'A'<=label<='Z'
                     and label not in 'IOZ' else None)
            if order is None or previous is not None and order<=previous:
                pending.extend(m['handle'] for m in entry['members'])
            if order is not None:
                previous = order
        table.extend(axes)
    report(rows,emit,'A27','registered-axis-numbers',
           dict(mode=scope['mode'], referenceFloor=scope['referenceFloor'], controls=notes,
                axes=table, pending=sorted(set(pending))),instances,errors,pending,
           '按源墙端点及重开实测轴线双向核同位同号、普通号顺序。推定平移仅供复核，未验证持久身份迁移和改号。')


def perimeter(rows, audit, source, instances, links, emit):
    floors, excluded = wall_sets(audit.b)
    if not floors or not audit.outer.get('panels'):
        return
    errors, pending = [], []
    evidence = {}
    body = {h for handles in floors.values() for h in handles}
    walls = {h for h,w in source.items() if w.get('type')=='TDbWall' and h not in audit.ref}
    unassigned = walls-body-set(excluded)
    pending.extend(unassigned)
    fences = {h: r for h,r in excluded.items() if '围墙' in str(r.get('usage',''))}
    # An exclusion from wall-height review alone is not proof of an enclosure.
    for h in body:
        r = source.get(h,{})
        if '围墙' in str(r.get('wallUsage','')) or '围墙' in str(r.get('layer','')):
            pending.append(h)
    fence_records = {}
    if fences:
        from p1_rooms import _host_projections, _survey_wall, _linework
        openings = [r for h,r in source.items() if h not in audit.ref and r.get('type')=='TDbOpening']
        items = [(h,line) for h in fences if h in source for line in _linework([_survey_wall(source[h])])]
        attached = _host_projections(openings,items)
        for h in fences:
            pair = _ends(source.get(h,{}))
            gates = {o['handle']:audit.raw.get(o['handle'],{}).get('openingLabel')
                     for o,_,_ in attached.get(h,[])}
            fence_records[h] = dict(sourceLength=dist(*pair) if pair else None, openings=gates,
                                    present=audit.raw.get(h,{}).get('type')=='TDbWall',
                                    mainHeight=h in audit.guard.get('wallHeights',{}))
            if fence_records[h]['mainHeight']:
                errors.append(h)
            pending.append(h)  # Separate length and gate adoption still require evidence.
            pending.extend(gates)
    outer = {c['handle']:(p,s,side) for p in audit.outer['panels']
             for s,side in p['result']['sides'].items() for c in side.get('paperChains',[])}
    for f in audit.guard['floors']:
        floor = str(f.get('floor'))
        if floor not in floors:
            continue
        view = f.get('view')
        handles = floors[floor]
        points = controls(source, handles)
        if not points:
            pending.append(floor)
            continue
        span = [[min(p[i] for p in points),max(p[i] for p in points)] for i in (0,1)]
        for h in handles:
            pair = _ends(source.get(h,{}))
            actual = _ends(audit.raw.get(h,{}))
            if not pair or not actual or any(dist(p,q)>TOL_MM for p,q in zip(pair,actual)):
                pending.append(h)
        frames = {}
        for h,r in audit.raw.items():
            if h in audit.ref or r.get('layer','').lower()!='defpoints' or not r.get('bounds'):
                continue
            lo,hi = r['bounds']
            middle = [(lo[i]+hi[i])/2 for i in (0,1)]
            if in_view(middle, audit.guard['floors'])==view and r.get('closed') and len(r.get('vertices',[]))==4:
                frames[h] = [lo[:2],hi[:2]]
        if len(frames)!=4:
            pending.append('frames:'+floor)
        ordered = sorted(frames, key=lambda h:frames[h][0][0], reverse=True)
        chains = {}
        covered = set()
        for d in audit.b.get('dimensions',[]):
            role = d.get('role')
            if d.get('view')!=view or role not in ('opening','axes','total'):
                continue
            h = links.get(d['key'])
            if not h or h not in outer:
                pending.append(d['key'])
                continue
            panel,side,check = outer[h]  # Panel ordering is not necessarily floor ordering.
            grips = audit.dims.get(h,{}).get('grips',[])
            if len(grips)<4 or side!=d.get('side'):
                errors.append(h)
                continue
            j = 0 if side in ('north','south') else 1
            k = 1-j
            end = int(side in ('north','east'))
            panel_span = [panel.get('xSpan'),panel.get('ySpan')]
            along = [p[j] for p in grips[2:2+len(d['points'])]]
            if len(along)<2 or len(along)!=len(d['points']):
                errors.append(h)
                continue
            frame = ordered[{'opening':1,'axes':2,'total':3}[role]] if len(ordered)==4 else None
            aligned = frame and abs(frames[frame][end][k]-grips[0][k])<=TOL_MM
            chains[h] = dict(side=side,role=role,stations=along,frame=frame,
                             baseline=grips[0][k],panelSpan=panel_span,aligned=bool(aligned))
            if (not aligned or not all(panel_span) or
                    any(abs(u-w)>TOL_MM for i in (0,1) for u,w in zip(panel_span[i],span[i])) or
                    min(along)<span[j][0]-TOL_MM or max(along)>span[j][1]+TOL_MM):
                pending.append(h)
            if role in ('total','axes'):
                covered.add((side,role))
                if check.get('missingRoles') or check.get('missingTier2Stations'):
                    errors.append(h)
                if any(abs(u-w)>TOL_MM for u,w in zip([min(along),max(along)],span[j])):
                    pending.append(h)
        if len(covered)!=8:
            pending.append('sides:'+floor)
        labels = {}
        for h,x in instances.items():
            if x['view']!=view:
                continue
            run = straight(*x['segment'])
            if not run:
                pending.append(h)
                continue
            j,c,_,_ = run
            k = 1-j
            labels[h] = dict(line=x['line'],coordinate=c,sourceWalls=x.get('sourceWalls',[]),
                             excludedWalls=x.get('excludedWalls',[]))
            if not x.get('sourceWalls'):
                pending.append(h)
            if (c<span[k][0]-TOL_MM or c>span[k][1]+TOL_MM or not ordered or
                    not any(abs(x['anchor'][j]-p[j])<=TOL_MM for p in frames[ordered[0]])):
                pending.append(h)
        evidence[floor] = dict(walls=handles,sourceSpan=span,frames=frames,chains=chains,axes=labels,
                               layout=f.get('layout'),plotChecked=f.get('layout') in audit.ink.get('checkedLayouts',[]))
    if evidence:
        objects = walls|set(instances)|{h for f in evidence.values() for t in ('frames','chains') for h in f[t]}
        report(rows,emit,'D31','body-perimeter-readback',
               dict(floors=evidence,excludedWalls=excluded,unassigned=sorted(unassigned),
                    fenceHandles=sorted(fences),fences=fence_records,pending=sorted(set(pending))),
               objects,errors,pending,
               '按逐墙层高归属、墙端范围与独立外围实测核主链、轴端和四框。未登记围墙不推定无围墙，附属构件、围墙长度和门号另核。')


def bathroom_entries(rows, audit, source, emit):
    from p1_rooms import _host_projections, _survey_wall, _linework
    topology = audit.p0.get('bathroomTopology') or {}
    rooms = topology.get('rooms', [])
    if not topology.get('verified') or not rooms:
        return
    captions = {r['handle']:r for r in audit.b.get('captions', [])}
    measured, pending, errors = {}, [], []
    partitions = {}
    for room in rooms:
        inner = set(room.get('mergedPartitions', []))
        partitions[room['id']] = sorted(inner)
        hosts = set(room.get('wallHandles', [])) | inner
        for h in room.get('doors', []):
            connections = []
            for model in (source, audit.raw):
                items = [(k,t) for k in sorted(hosts) if k in model
                         for t in _linework([_survey_wall(model[k])])]
                connections.append(sorted(_host_projections([model[h]],items)) if h in model else [])
            before, after = connections
            obj = audit.model.get(h,{})
            caption = captions.get(h,{})
            number = caption.get('number')
            entry = len(before)==1 and before[0] not in inner
            measured[h] = dict(room=room['id'],floor=room['floor'],sourceHosts=before,finalHosts=after,
                               entry=entry,expected=number,actual=obj.get('openingLabel'),texts=positions(obj))
            if not entry or not number or caption.get('kind')!='door':
                pending.append(h)
            elif not obj or obj.get('openingLabel')!=number or number not in positions(obj):
                errors.append(h)
            elif before!=after:
                pending.append(h)
    # A boundary door in a 120 mm wall is not evidence of an internal dividing wall.
    if not any(partitions.values()) and all('mergedPartitions' in r for r in rooms):
        if rows['A19']['status']=='unverified':
            rows['A19'].get('generation',{}).update(relatedHandles=[])
            rows['A19'].update(executed=True, applicability='no-observed-trigger',
                executionScope='bathroom-partition-inventory',
                terminalCheck=dict(objects=sorted(partitions),checks=dict(mergedPartitions=partitions),
                                   errors=[],status='unverified'),
                reason='本单已核卫生间拓扑未识别内部合并隔墙，未验证其无号局部定位线和尺寸测点。')
    elif any(partitions.values()):
        pending.extend(h for ids in partitions.values() for h in ids)
    if measured or pending:
        report(rows,emit,'D14','bathroom-boundary-doors',
               dict(doors=measured,partitions=partitions),measured,errors,pending,
               '按卫生间边界和实际墙厚复核入口门宿主、原生编号及可见文字。内部隔门和相应尺寸取消另核。')


def inspect_scope(rows, audit, source, facts, emit):
    if not source or audit.guard.get('mmPerUnit')!=1 or not audit.guard.get('floors'):
        return
    links = facts.get('byKey') or {}
    if links and audit.b.get('axes') and any(x['key'] in links for x in audit.b['axes']):
        scope = audit.guard.get('axisScope') or freeze_scope(source,audit.guard,audit.b)
        instances, bad, unclear = axis_instances(audit,links)
        occupancy(rows,audit,source,scope,instances,bad,unclear,emit)
        registry(rows,audit,source,scope,instances,bad,unclear,emit)
        perimeter(rows,audit,source,instances,links,emit)
    bathroom_entries(rows,audit,source,emit)
