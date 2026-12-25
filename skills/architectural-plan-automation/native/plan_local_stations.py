from __future__ import annotations
import math

def _local_component(points, offset, columns, steps):
    """Check actual station locations, not just paper scale or dimension text."""
    if len(points) < 2 or not 0 < abs(offset) < 1200:
        return False
    j = int(abs(points[-1][1]-points[0][1]) > abs(points[-1][0]-points[0][0]))
    k = 1-j
    normal = points[0][k]
    stations = sorted(p[j] for p in points)
    if any(abs(p[k]-normal) > .05 for p in points):
        return False

    def matches(values):
        return len(values) == len(stations) and all(
            abs(a-b) <= .05 for a,b in zip(sorted(values),stations))

    # Each section contributes both faces, with no unaccounted station in between.
    faces = set()
    for shape in columns:
        b = shape.bounds
        if (b[j] >= stations[0]-.05 and b[j+2] <= stations[-1]+.05
                and min(abs(b[k]-normal),abs(b[k+2]-normal)) <= .05):
            faces.update((b[j],b[j+2]))
    if matches(faces):
        return True
    for step in steps:
        start, end = step.get("point"), step.get("endPoint")
        width = step.get("widthMM") or 0
        if not start or not end or width <= 0 or step.get("isRamp"):
            continue
        along = int(abs(end[1]-start[1]) > abs(end[0]-start[0]))
        if abs(end[1-along]-start[1-along]) > .05 or abs(end[along]-start[along]) <= .05:
            continue
        if j != along:
            if abs(normal-start[k]) <= .05 and matches([start[j]-width/2,start[j]+width/2]):
                return True
        elif abs(abs(normal-start[k])-width/2) <= .05:
            sign = 1 if end[j] > start[j] else -1
            run = step.get("treadWidthMM") or 0
            count = int(step.get("risers") or 1)-1
            if count < 0 or count >= len(stations) or (count and run <= 0):
                continue
            values = [start[j]+sign*run*i for i in range(count+1)]
            if step.get("landingDepthMM"):
                values.append(values[-1]+sign*step["landingDepthMM"])
            if matches(values):
                return True
    return False


def _sections(rows):
    from plan_physical_checks import _column_profiles, component_profiles
    for row in rows:
        if row.get("type") == "TDbColumn":
            yield from component_profiles(row)
        else:
            yield from _column_profiles(row)


def _measured_steps(rows):
    """A native ascent arrow must start on the actual outdoor tread."""
    paths = [r["vertices"] for r in rows if r.get("layer") == "A-室外构件"
             and r.get("visibleForPlot") and r.get("vertices") and not any(r.get("bulges") or ())]
    for row in rows:
        grips = row.get("grips") or []
        if row.get("type") != "TDbSymbArrow" or not row.get("visibleForPlot") or len(grips)<2:
            continue
        start,end = grips[:2]
        for path in paths:
            for a,b in zip(path,path[1:]):
                mid = [(a[i]+b[i])/2 for i in (0,1)]
                if math.dist(mid,start[:2]) <= .05 and min(abs(a[i]-b[i]) for i in (0,1)) <= .05:
                    yield dict(point=start,endPoint=end,widthMM=math.dist(a[:2],b[:2]))


def _step_return(points,model,axis):
    """Match an outer stair width or run to the actual side returns and equal treads."""
    paths=[r['vertices'] for r in model.values() if r.get('layer')=='A-室外构件'
           and r.get('visibleForPlot') and r.get('vertices') and not any(r.get('bulges') or ())]
    for j in (0,1):
        k=1-j
        runs={}
        for path in paths:
            if len(path)!=2:continue
            a,b=path
            if abs(a[j]-b[j])>.05 or abs(a[k]-b[k])<600:continue
            runs.setdefault(tuple(sorted(round(p[k],2) for p in path)),[]).append(round(a[j],2))
        for (lo,hi),ts in runs.items():
            ts.sort()
            if len(ts)<3 or not 150<=ts[1]-ts[0]<=600 or any(
                    abs(x-ts[0]-i*(ts[1]-ts[0]))>.05 for i,x in enumerate(ts)):continue
            for end in (ts[0],ts[-1]):
                sides=[(min(p[k] for p in v),max(p[k] for p in v)) for v in paths if len(v)==4
                       and abs(v[1][j]-end)<.05 and abs(v[2][j]-end)<.05
                       and abs(v[0][k]-v[1][k])<.05 and abs(v[2][k]-v[3][k])<.05
                       and abs(v[0][j]-v[3][j])<.05 and abs(v[0][j]-end)>1]
                ends=[(l,r) for l,x in sides for y,r in sides if abs(x-lo)<.05 and abs(y-hi)<.05]
                if len(ends)!=1:continue
                left,right=ends[0]
                if j!=axis:
                    if len(points)==2 and all(abs(p[j]-end)<.05 and abs(p[k]-t)<.05
                            for p,t in zip(sorted(points,key=lambda p:p[k]),(left,right))):return True
                elif len(points)==len(ts)+1 and min(abs(points[0][k]-x) for x in (left,right))<.05:
                    values=sorted(p[j] for p in points)
                    if end==ts[0]:values.reverse()
                    if all(abs(x-y)<.05 for x,y in zip(values[1:],ts if end==ts[-1] else ts[::-1])) and any(
                            len(v)==2 and all(abs(p[k]-points[0][k])<.05 for p in v) and
                            all(abs(x-y)<.05 for x,y in zip(sorted(values[:2]),sorted(p[j] for p in v))) for v in paths):
                        return True
    return False


def _local_dimension(row, columns, steps, declared, model=None):
    from plan_drawing_scope import dimension_matches
    vals = row.get("dimensionValues") or []
    grips = row.get("grips") or []
    if (not vals or len(grips)<len(vals)+3 or not row.get("dimensionFixedExtOn")
            or abs(float(row.get("dimensionFixedExtLen") or 0)-500) >= .1
            or abs(float(row.get("dimensionScale") or 0)-75) >= .1):
        return False
    points = grips[2:len(vals)+3]
    if any(abs(math.dist(a[:2],b[:2])-v) > .05 for a,b,v in zip(points,points[1:],vals)):
        return False
    axis = int(abs(points[-1][1]-points[0][1]) > abs(points[-1][0]-points[0][0]))
    if (abs(grips[0][1-axis]-grips[1][1-axis]) > .05
            or any(abs(a[axis]-b[axis])>.05 for a,b in zip(grips[:2],(points[0],points[-1])))):
        return False
    if declared is not None:
        matched=[d for d in declared if d.get("role")=="local" and dimension_matches(row,d)]
        if len(matched)!=1:
            return False
        d=matched[0]
        if 'recessWalls' in d:
            from rule_recess_repair import matches_return
            return (row.get('layer')==d.get('layer') and row.get('visibleForPlot',True)
                    and matches_return(d,model or {},d['recessWalls']))
    offset=grips[0][1-axis]-points[0][1-axis]
    return _local_component(points,offset,columns,steps) or (declared is not None and 0<abs(offset)<1200
        and all(abs(p[1-axis]-points[0][1-axis])<.05 for p in points) and _step_return(points,model or {},axis))


