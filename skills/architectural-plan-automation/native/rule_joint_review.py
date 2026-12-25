"""Compare two independent linework inventories. Geometry alone never authorizes erasure."""
from collections import Counter
from math import dist
from shapely import STRtree, box
from rule_geometry import EPS, overlap, strokes


def bounds(p,q):
    return box(min(p[0],q[0])-EPS,min(p[1],q[1])-EPS,max(p[0],q[0])+EPS,max(p[1],q[1])+EPS)


def inventory(model,roots,exclude):
    segments, direct, openings = {},[],[]
    for h,obj in model.items():
        if h in exclude or obj.get('visibleForPlot') is False:
            continue
        if obj.get('type') in ('TDbOpening','TDbGroupOpening','TDbCornerWin'):
            for i,part in enumerate(obj.get('parts',())):
                if part.get('kind')=='line' and part.get('visibleForPlot',True):
                    openings.append((h,i,part['a'][:2],part['b'][:2]))
        if h not in roots:
            continue
        profile = obj.get('lineworkProfile') or obj.get('geometry') or obj
        for path,depth,p,q in strokes(profile,h):
            if dist(p,q)<=EPS:
                continue
            segments[path]=(h,depth,p,q)
            if not depth:
                direct.append(path)
    return segments,sorted(direct),openings


def pair_scan(model,segments,direct):
    pairs = {}
    tree = STRtree([bounds(*segments[k][2:]) for k in direct])
    for i,path in enumerate(direct):
        h,_,p,q = segments[path]
        for j in tree.query(bounds(p,q)):
            if j<=i:
                continue
            part = direct[j]
            other,_,u,w = segments[part]
            size = overlap(p,q,u,w)
            if size<=EPS:
                continue
            whole = abs(dist(p,q)-size)<=EPS and abs(dist(u,w)-size)<=EPS
            pairs[path,part] = dict(paths=[path,part],overlapMM=round(size,4),
                kind='duplicate' if whole else 'partial',segments=[[p,q],[u,w]],
                layers=[model[h]['layer'],model[other]['layer']])
    return pairs


def compare_pairs(before,after,old_lines,new_lines,confirmed,cleared):
    records = []
    for key in sorted(before.keys()|after.keys()):
        old,new = before.get(key),after.get(key)
        item = dict(old or new, bothVisible=bool(new),reopened=new,
                    sourceOverlapMM=old['overlapMM'] if old else 0)
        roots = [(old_lines.get(p) or new_lines[p])[0] for p in key]
        item['roots'] = roots
        item['componentEvidence'] = {h:confirmed[h] for h in roots if h in confirmed}
        if new:
            item['result'] = 'retained-overlap' if old else 'new-overlap'
        elif all(p in new_lines for p in key):
            item['result'] = 'separated-on-reopen'
        elif all(p in new_lines or cleared.get(h) in [x[0] for x in new_lines.values()]
                 for p,h in zip(key,roots)):
            item['result'] = 'verified-replacement'
        else:
            item['result'] = 'unresolved-path'
        records.append(item)
    return records


def scan_openings(segments,openings,model):
    tree = STRtree([bounds(u,w) for _,_,u,w in openings])
    hits = []
    for path,(h,depth,p,q) in sorted(segments.items()):
        for idx in sorted(tree.query(bounds(p,q))):
            other,index,u,w = openings[idx]
            size = overlap(p,q,u,w)
            if size>EPS:
                hits.append(dict(source=h,path=path,depth=depth,opening=other,partIndex=index,
                                 openingSegment=[u,w],layer=model[h].get('layer'),
                                 overlapMM=round(size,4),segment=[p,q]))
    return hits


def compare_hits(old_hits,current,new_lines,new_openings):
    """Path and physical opening identity persist even when part order changes."""
    seen = {(x['path'],x['opening']) for x in old_hits}
    by_pair = {}
    for x in current:
        pair = x['path'],x['opening']
        x['result'] = 'retained-overlap' if pair in seen else 'new-overlap'
        by_pair[pair] = max(by_pair.get(pair,0),x['overlapMM'])
    for x in old_hits:
        pair = x['path'],x['opening']
        if pair in by_pair:
            x.update(finalOverlapMM=by_pair[pair],result='retained-overlap')
        elif x['path'] not in new_lines or x['opening'] not in new_openings:
            x.update(finalOverlapMM=None,result='unresolved-path')
        else:
            x.update(finalOverlapMM=0,result='separated-on-reopen',
                     reopenedSegment=list(new_lines[x['path']][2:]))


def examine(audit,rows,src,emit,facts):
    from source_edge_check import audit_pairs, check_furniture, check_survivor
    roots = {h for h,x in src.items() if h not in audit.ref and
             x.get('type') in ('AcDbLine','AcDbPolyline','AcDbBlockReference')}
    if not roots:
        return
    old,direct,openings = inventory(src,roots,audit.ref)
    new,final_direct,final_openings = inventory(audit.model,roots,audit.ref)
    profiles = (getattr(audit,'label_inputs',{}) or {}).get('componentNotes',{})
    ledger = audit.account.get('ledger',{})
    planned = {p['drop']:p for p in audit.guard.get('coincidentLines',[])}
    cleared = {h:p['keep'] for h,p in planned.items() if check_survivor(p,src,audit.raw)
               and ledger.get(h,{}).get('replacements')==[p['keep']]
               and any(r.get('outcome')=='compacted' and all(r.get(k)==p[k] for k in
                       ('keep','drop','originalLayer','targetLayer','ends'))
                       for r in (facts.get('coincidentLines') or []))}
    pairs = compare_pairs(pair_scan(src,old,direct),pair_scan(audit.model,new,final_direct),
                          old,new,profiles,cleared)
    audit_pairs(audit,rows,src,emit,facts,pairs)
    active = [x for x in pairs if x['bothVisible'] or x['result']=='unresolved-path']
    if direct or final_direct:
        emit('NC07','collinear-source-pairs',dict(segments=len(direct),reopenedSegments=len(final_direct),
             pairs=pairs,verifiedReplacements=cleared),[],
             '分别在源图和重开图实算线段交集。已核替代边与仍可见的局部重叠分列，保留构件轮廓。',
             objects=sorted({x[0] for x in [*old.values(),*new.values()] if not x[1]}))
        if active and rows['NC07']['status'] not in ('failed','paused','retired'):
            rows['NC07'].update(status='pending',reason='搭接线按两次实测逐对列明，保留待核用途的构件和局部线。',
                reviewObjects=[' ↔ '.join(x['paths']) for x in active])
    hits = scan_openings(old,openings,src)
    current = scan_openings(new,final_openings,audit.model)
    compare_hits(hits,current,new,{h for h,*_ in final_openings})
    for x in hits:
        x['retainedRoot'] = x['source'] in audit.model
    for x in hits+current:
        h = x['source']
        x['componentEvidence'] = profiles.get(h)
        x['operation'] = ledger.get(h,{}).get('operation')
        x['reason'] = ('重开路径或原生直线缺失，未证明已处理' if x['result']=='unresolved-path'
            else '本次重开已无共线，另核构件连续性' if x['result']=='separated-on-reopen'
            else '已有构件用途说明，保留并核实重合边' if profiles.get(h)
            else '核用途及原生门窗线型，保留原件和成员路径')
    check_furniture(audit,src,hits,current,emit)
    pending = current+[x for x in hits if x['finalOverlapMM'] is None
                       or (x['finalOverlapMM']==0 and x.get('memberRetained') is False)]
    if openings or final_openings:
        tally = Counter('direct' if d==0 else 'block' if d==1 else 'nested' for _,d,*_ in old.values())
        emit('NC19','source-versus-opening',dict(segments=dict(tally),nativeStrokes=len(final_openings),
             sourceNativeStrokes=len(openings),hits=hits,currentHits=current),[],
             '逐图核直接对象、普通块及嵌套成员与同图原生门窗直线的重合。弧线另核，未按层名豁免。',
             objects=sorted({x[0] for x in [*old.values(),*new.values()]}))
        if pending and rows['NC19']['status'] not in ('failed','paused','retired'):
            rows['NC19'].update(status='pending',reviewObjects=sorted({x['source'] for x in pending}),
                                reason='按重开实测共线或未核回路径列项，构件成员完整仍需核实线条用途。')
    if pending or active:
        objects = sorted({x['source'] for x in pending}|{h for x in active for h in x['roots']})
        emit('NC18','unresolved-linework',dict(openings=pending,linePairs=active),[],
             '按实际对象、两端点、来源路径和重开结果登记未明线段。保留用途未明对象，不以共线决定删除。',objects=objects)
        if rows['NC18']['status'] not in ('failed','paused','retired'):
            rows['NC18'].update(status='pending',reviewObjects=objects)
