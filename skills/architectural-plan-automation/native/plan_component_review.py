"""Check assigned door changes and both column faces against reopened CAD entities."""
import math
from plan_drawing_scope import dimension_matches
from plan_components import door_check, _project
from plan_opening_clearance import parts


def column_witnesses(columns, model, dims):
    results = []
    used = set()
    for col in columns:
        h = col['sourceHandle']
        x,y = col['center']
        matches = [r for r in model if r['type']=='TDbColumn' and r.get('columnSection')=='矩形'
                   and math.dist([x,y],[(a+b)/2 for a,b in zip(*r['bounds'])][:2])<.02]
        for axis in (0,1):
            key = f'column-{h}-{axis}'
            expected = [d for d in dims if d.get('key')==key]
            actual = [r for r in model if r['type']=='TDbDimension2' and r.get('dimensionScale')==75
                      and len(expected)==1 and dimension_matches(r,expected[0])]
            item = dict(source=h,axis=axis,verified=False)
            results.append(item)
            if len(matches)!=1 or len(actual)!=1 or actual[0]['handle'] in used:
                continue
            r = actual[0]
            used.add(r['handle'])
            pts = r['grips'][2:4]
            lo,hi = matches[0]['bounds']
            extent = hi[axis]-lo[axis]
            vals = r.get('dimensionValues',[])
            faces = sorted(pt[axis] for pt in pts)
            item.update(column=matches[0]['handle'],dimension=r['handle'],points=pts,values=vals,
                        extent=extent,verified=(len(vals)==1 and abs(vals[0]-extent)<.02
                        and abs(faces[0]-lo[axis])<.02 and abs(faces[1]-hi[axis])<.02
                        and min(abs(pts[0][1-axis]-pt[1-axis]) for pt in (lo,hi))<.02
                        and abs(extent-col['depthMM' if axis else 'widthMM'])<.02))
    return results


def component_review(survey,model,basis,evidence):
    source = {r['handle']:r for r in survey}
    final = {r['handle']:r for r in model}
    walls = [r for r in model if r['type']=='TDbWall']
    active = [r for r in survey if r['handle'] in final]
    cap = {c['handle']:c for c in basis['captions']}
    issues = []
    openings = []
    approved = evidence['openings'].get('dimensions',{})
    for h,old in source.items():
        if old['type']!='TDbOpening':
            continue
        item = dict(handle=h,verified=False)
        openings.append(item)
        try:
            new = final[h]
            adopt = approved.get(h,{})
            auto=(adopt.get('moveAuthorization') or {}).get('basis')=='TL11-auto'
            expected = _project(old,adopt['delta'],False if auto else adopt['mirrorAcrossWall'],
                                False if auto else adopt.get('reverseHinge',False)) if 'delta' in adopt else old
            span = sorted(p[:2] for p in new['grips'][1:3])
            target = sorted(p[:2] for p in expected['grips'][1:3])
            j = int(abs(span[0][1]-span[1][1])>abs(span[0][0]-span[1][0]))
            k = 1-j
            x = new['grips'][0][k]
            hosts = [w for w in walls if max(abs(w[t][k]-x) for t in ('wallStart','wallEnd'))<.02
                     and min(w['wallStart'][j],w['wallEnd'][j])<=span[0][j]+.02
                     and max(w['wallStart'][j],w['wallEnd'][j])>=span[1][j]-.02]
            host, = hosts
            axes = [host['wallStart'],host['wallEnd']]
            arc = sorted(t['middle'] for t in new['parts'] if t['kind']=='arc')
            want = sorted(t['middle'] for t in parts(expected['geometry']) if t['kind']=='arc')
            text, = [t for t in new['parts'] if t['kind']=='text' and t['value']==cap[h]['number']]
            side = 1 if sum(pt[k] for pt in text['bounds'])>2*x else -1
            dims = old.get('sourceListDimensions') or {}
            fields = ('openingWidth','openingHeight','openingWinSill','openingDoorSill')
            distance = min(abs(pt[k]-x) for pt in text['bounds'])-host['wallTotalWidth']/2
            item.update(host=host['handle'],span=span,arc=arc,number=text['value'],side=side,
                        clearance=distance,font=text['font'],bigfont=text['bigfont'],
                        widthFactor=text['width'],height=new['openingTextHeight'],
                        properties={name:new.get(name) for name in fields})
            if len(want)==1:
                before = door_check(old,active)
                after = door_check(dict(expected,grips=new['grips']),walls+[r for r in active if r['type']!='TDbWall'])
                item.update(before=before,after=after)
                opening=before['openTo'] if auto else adopt.get('openTo')
                if auto:
                    auth=adopt['moveAuthorization']
                    from daily_details import measure_doors
                    measured=measure_doors(walls+[new],[cap[h]])[h]
                    if (after['host']!=auth['host'] or auth['sourceSHA256']!=basis['sourceSHA256']
                            or any(g is None or abs(g-w)>.1 for g,w in zip(measured['gaps'],auth['expectedGaps'],strict=True))
                            or abs(measured['gaps'][auth['side']]-auth['target'])>.1):
                        raise ValueError('自动移门与冻结依据不符')
                if 'delta' in adopt and (after['obstacles'] or after['openTo']!=opening
                        or (not auto and abs(after['jambMM']-after['standardMM'])>.01)
                        or before['host']!=after['host']):
                    raise ValueError('净垛、开向或干涉不符')
            if (new['type']!='TDbOpening' or not all(math.dist(a,b)<.02 for a,b in zip(span,target,strict=True))
                    or not all(math.dist(a,b)<.02 for a,b in zip(arc,want,strict=True))
                    or any(math.dist(a,source[host['handle']][key])>.02 for a,key in zip(axes,('wallStart','wallEnd')))
                    or abs(math.dist(*span)-new['openingWidth'])>.02
                    or any(dims.get(name)!=new[name] for name in ('openingWidth','openingHeight',
                           'openingWinSill' if cap[h]['kind']=='window' else 'openingDoorSill'))
                    or new['openingLabel']!=text['value'] or new['openingTextStyle']!='_TCH_WINDOW'
                    or abs(text['width']-.65)>.001 or abs(new['openingTextHeight']-2.5)>.001
                    or text['font'].lower()!='simplex' or text['bigfont'].lower()!='gbcbig'
                    or any((pt[k]-x)*side>=0 for pt in arc) or abs(distance-120)>.02):
                raise ValueError('实体、宿主、洞边、门弧或编号属性不符')
            item['verified']=True
        except (KeyError,TypeError,IndexError,ValueError) as exc:
            issues.append(dict(check='component-opening',object=h,detail=str(exc)))
    columns = column_witnesses(evidence['confirmedComponents']['columns'],model,basis['dimensions'])
    for c in columns:
        if not c['verified']:
            issues.append(dict(check='component-column',object=c['source'],detail=f"柱截面缺轴向 {c['axis']} 实测"))
    return dict(openings=openings,columns=columns,issues=issues)
