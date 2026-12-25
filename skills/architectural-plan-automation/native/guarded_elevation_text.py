"""Translate a frozen, per-object source decision into a native text grip job."""
import math
from collections import Counter
from plan_runtime_identity import read, digest

KIND = 'TDbSymbElevation'


def _xy(p):
    if (not isinstance(p,(tuple,list)) or len(p) not in (2,3)
            or not all(type(v) in (int,float) and math.isfinite(v) for v in p)
            or (len(p)==3 and p[2]!=0)):
        raise ValueError('标高夹点坐标无效')
    return list(p[:2])


def _word(obj):
    geometry=obj.get('geometry') or {}
    if geometry.get('visibleForPlot') is not True:
        return None
    words=[t.get('value') for c in geometry.get('children',[]) if c.get('visibleForPlot')
           for t in c.get('children',[]) if t.get('type')=='AcDbText' and t.get('visibleForPlot')]
    if len(words)==1 and isinstance(words[0],str) and words[0].strip():
        return words[0].replace('%%P','±')


def approved_moves(rows,guard):
    """No layout inference or room for an additional target on the guarded path."""
    from p0_lineage import index
    changes=index(guard['changes'])
    relevant={h:c for h,c in changes.items() if c.get('type')==KIND and c.get('operation')=='modify'
              and 'grips' in (c.get('expected') or {})}
    if not relevant:
        return []
    source=index(rows)
    jobs=[]
    for h,c in relevant.items():
        mark=source.get(h,{})
        expected=c['expected']
        before=mark.get('grips') or []
        after=expected.get('grips') or []
        if (c.get('approved') is not True or mark.get('type')!=KIND
                or not all(str(c.get(k) or '').strip() for k in ('purpose','reason','evidence','floor'))
                or h in guard.get('referenceHandles',[]) or set(expected)!={'grips'}
                or len(before)!=4 or len(after)!=4):
            raise ValueError('标高文字缺唯一原件、完整夹点或逐件签认 '+h)
        before=list(map(_xy,before))
        after=list(map(_xy,after))
        if before[:3]!=after[:3]:
            raise ValueError('不得变更标高测点或引线夹点 '+h)
        if before[3]==after[3]:
            continue
        def inside(f,p):
            if not f.get('bounds'):
                return False
            lo,hi=f['bounds']
            return all(lo[i]<=p[i]<=hi[i] for i in (0,1))
        floors=guard['floors']
        for point in before+[after[3]]:
            if [str(f['floor']) for f in floors if inside(f,point)]!=[str(c['floor'])]:
                raise ValueError('标高夹点楼层不唯一或超出签认图幅 '+h)
        value=_word(mark)
        dx,dy=[b-a for a,b in zip(before[3],after[3])]
        if not value or not math.isfinite(dx) or abs(dy)>500:
            raise ValueError('缺原生标高读值或超出原生移字能力 '+h)
        job=dict(handle=h,anchor=before[0],value=value,textOffsetX=dx)
        job['from']=before[3]
        if dy:
            job['textOffsetY']=dy
        jobs.append(job)
    return jobs


def require_binding(plan,basis,root):
    guard=basis.get('sourceGuard') or {}
    if (not root or any(d.get('rootSourceSHA256')!=root for d in (plan,basis,guard))
            or plan.get('sourceChanges')!=guard.get('changes')
            or digest(basis['sourceSurvey'])!=guard['surveySHA256']):
        raise ValueError('标高移字与根图或冻结测读不一致')
    jobs=approved_moves(read(basis['sourceSurvey'])['objects'],guard)
    if any(d.get('elevationTextMoves',[])!=jobs for d in (plan,basis,guard)):
        raise ValueError('标高文字作业不匹配逐件签认')
    return jobs


def repair_spec(root,current,jobs,guard):
    payload=dict(originalSHA256=root,inputSHA256=current,elevationTextMoves=jobs)
    if guard:
        if root!=guard['rootSourceSHA256'] or jobs!=guard.get('elevationTextMoves'):
            raise ValueError('标高返修缺冻结依据')
        payload.update(rootSourceSHA256=root,sourceChanges=guard['changes'])
    return payload


def _lines(obj):
    # Order and drawing direction may change. Match actual endpoints and multiplicity.
    return Counter(tuple(sorted((_xy_tuple(p['a']),_xy_tuple(p['b']))))
                   for p in obj.get('parts',[]) if p.get('kind')=='line' and p.get('visibleForPlot',True))


def _xy_tuple(p):
    return tuple(round(v,6) for v in _xy(p))


def check_protected(moves,src,dst):
    from plan_placement import check_elevation_moves
    errors=list(check_elevation_moves(moves,src.values(),dst.values()))
    for job in moves:
        h=job['handle']
        a,b=src.get(h,{}),dst.get(h,{})
        original=a.get('grips') or []
        current=b.get('grips') or []
        if (len(original)!=4 or len(current)!=4 or not _lines(a)
                or _lines(a)!=_lines(b) or any(_xy_tuple(p)!=_xy_tuple(q)
                       for p,q in zip(original[:3],current[:3]))):
            errors.append(dict(check='elevation-leader',object=h,view=None,
                               detail='标高测点、引线夹点或可见线段未核回 '+h))
    return errors
