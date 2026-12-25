"""Compare the immutable source grid to actual native geometry, independently of writer handles."""
from math import dist
from plan_placement import folded_station

TOL = .011


def close(a,b):
    return len(a)==len(b) and all(abs(x-y)<TOL for x,y in zip(a,b))


def audit_grid(grid, rows):
    issues=[]
    records=[]
    axes=[]
    labels=[]
    frames=[]
    used=set()
    def error(code,obj,detail):
        issues.append(dict(check=code,object=obj,detail=detail))
    for pending in grid.get('pending',[]):
        if len(pending)>2:
            error('A30-alignment',str(pending[:2]),pending[2])
    for registration in grid['registration']:
        if not registration['verified']:
            error('A32-registration',str(registration['floors']),'共同非共线点不足或配准残差超限')
    for level,data in grid['levels'].items():
        name=data['layout']
        edges=[data['sides'][s]['edge'] for s in ('west','south','east','north')]
        def find(kind,layer):
            for r in rows:
                if r['type']!=kind or (layer and r.get('layer')!=layer):
                    continue
                if r.get('handle') in used:
                    continue
                yield r
        for offset in (1800,2600,3400,4200):
            box=[edges[0]-offset,edges[1]-offset,edges[2]+offset,edges[3]+offset]
            hits=[r for r in find('AcDbPolyline','Defpoints') if r.get('bounds') and
                  close(sum(r['bounds'],[]),box)]
            if len(hits)!=1:
                error('Y07-count',name,str(offset)+' 辅助框缺失或重复')
                continue
            r=hits[0]
            used.add(r['handle'])
            if not (r.get('closed') and r.get('layerACI')==8 and r.get('aci') in (256,8)
                    and not r.get('visibleForPlot',True) and r.get('linetypePatternLength',0)>0):
                error('Y08-frame',r['handle'],name+' 辅助框属性异常')
            frames.append(dict(layout=name,offset=offset,entity=r))
        for a in data['axes']:
            k=a['dim']
            x=a['station']
            lo,hi=a['service']
            for j,side in enumerate((('south','north'),('west','east'))[k]):
                if side in a['visible']:
                    if j:
                        hi=edges[3-k]+1800
                    else:
                        lo=edges[1-k]-1800
            hits=[]
            for r in find('AcDbLine','A-DOTE'):
                p=r.get('vertices',[])
                if len(p)==2 and close([v[k] for v in p],[x,x]) and close(sorted(v[1-k] for v in p),[lo,hi]):
                    hits.append(r)
            record=dict(layout=name,expected=a,ends=[lo,hi],actual=hits)
            axes.append(record)
            if len(hits)!=1:
                error('A10-scope',name,f"{a['handles']} 轴位 {x} 应有范围 {lo} 至 {hi}，命中 {len(hits)}")
            else:
                r=hits[0]
                used.add(r['handle'])
                if r.get('linetypeScale')!=1 or r.get('linetypePatternLength',0)<=0 or (
                        r.get('layerACI')!=1 or r.get('aci') not in (1,256) or not r.get('visibleForPlot')):
                    error('Y03-axis',r['handle'],name+' 比例、线型或图层属性异常')
        for side,info in data['sides'].items():
            k=info['dim']
            j=1-k
            edge=info['edge']
            sign=info['sign']
            prefix=name+' '+side
            previous=None
            for a in (a for a in data['axes'] if side in a['visible']):
                x=a['station']
                matches=[]
                for r in find('TDbAxisLabelSet','A-AXIS'):
                    for c in r.get('parts',[]):
                        if c.get('kind')!='circle':
                            continue
                        p=c['center']
                        if abs(p[j]-edge-sign*5400)>TOL or abs(r['grips'][0][k]-x)>TOL:
                            continue
                        matches.append((r,c))
                if len(matches)!=1:
                    error('A14-label',prefix,str(x)+' 应有轴圈缺失或重复')
                    continue
                r,c=matches[0]
                h=r['handle']
                used.add(h)
                center=c['center']
                texts=[t.get('value') for t in r['parts'] if t['kind']=='text']
                shift=center[k]-x
                gap=None if previous is None else center[k]-previous
                previous=center[k]
                if texts!=[a['number']] or abs(shift)>800+TOL or abs(c['radius']-400)>TOL or (
                        gap is not None and gap<900-TOL):
                    error('A14-layout',h,f"{prefix} 应为{a['number']} 实为{texts} 偏移{shift} 相邻距{gap}")
                if abs(shift)>TOL:
                    fold=folded_station(r,c,side,rows)
                    good=bool(fold)
                    if good:
                        used.add(fold['tail'])
                else:
                    arm=[t for t in r['parts'] if t['kind']=='line' and t.get('visibleForPlot')]
                    good=len(arm)==1 and all(abs(arm[0][z][k]-x)<TOL for z in ('a','b')) and close(
                        sorted(sign*(arm[0][z][j]-edge) for z in ('a','b')),[1800,5000])
                if not good:
                    error('A28-join',h,prefix+' 引线没有从真轴端径向接圆')
                labels.append(dict(layout=name,side=side,handle=h,number=a['number'],station=x,
                              centre=center,shift=shift,spacing=gap,joined=good))
            for tier,key in enumerate(('opening','axes','total'),1):
                expected=info[key]
                baseline=edge+sign*(1800+800*tier)
                matches=[]
                for r in find('TDbDimension2',None):
                    g=r.get('grips',[])
                    if len(g)>=2 and all(abs(pt[j]-baseline)<TOL for pt in g[:2]) and (
                            edges[k]-1<=g[0][k]<=edges[k+2]+1):
                        matches.append(r)
                if not expected and not matches:
                    continue
                if len(matches)!=1:
                    error('D30-chain',prefix,f'{key} 应有一条实际 {len(matches)}')
                    continue
                r=matches[0]
                h=r['handle']
                used.add(h)
                vals=r['dimensionValues']
                points=r['grips'][2:3+len(vals)]
                actual=[p[k] for p in points]
                missing=[x for x in expected if not any(abs(x-y)<TOL for y in actual)]
                extra=[x for x in actual if not any(abs(x-y)<TOL for y in expected)]
                if missing or extra or not close(expected,actual) or not all(abs(p[j]-edge)<TOL for p in points):
                    error(('D24','D03','D02')[tier-1]+'-stations',h,
                          f'{prefix} {key} 缺 {missing} 多 {extra} 或次序、投影基准错误')
                if not close([b-a for a,b in zip(actual,actual[1:])],vals) or abs(sum(vals)-(
                        expected[-1]-expected[0]))>.05:
                    error('D30-measurement',h,prefix+' 测值、分段或总长不闭合')
                if tier==1:
                    for op in info['openings']:
                        if not any(close(sorted(op['coords']),[a,b]) for a,b in zip(actual,actual[1:])):
                            error('D24-width',h,prefix+' 洞口缺失或被切分 '+op['handle'])
                records.append(dict(layout=name,side=side,tier=4-tier,expected=expected,actual=actual,
                                    values=vals,handle=h,missing=missing,extra=extra,baseline=baseline))
    for r in rows:
        if r['handle'] not in used and (r['type']=='TDbAxisLabelSet' or (
                r['type']=='AcDbLine' and r['layer'] in ('A-AXIS','A-DOTE')) or (
                r['type']=='AcDbPolyline' and r['layer']=='Defpoints')):
            error('A31-extra',r['handle'],'未登记的轴、引线、圈或辅助框')
    return dict(issues=issues,axes=axes,labels=labels,dimensions=records,frames=frames,verified=not issues)


def verify_nodes(tests, measured):
    chains={row['handle']:row['values'] for row in measured if len(row['values'])>1}
    errors=[]
    count=0
    for trial in tests:
        h=trial['handle']
        before=trial['before']
        if not close(chains.pop(h,[]),before) or [r['node'] for r in trial['results']]!=list(range(1,len(before))):
            errors.append(h)
        for result in trial['results']:
            count+=1
            values=list(before)
            i=result['node']
            delta=result['delta']
            values[i-1]+=delta
            values[i]-=delta
            if not (delta>0 and result['valid'] and close(values,result['moved']) and close(before,result['restored'])):
                errors.append(h)
    return dict(verified=bool(count and not errors and not chains),count=count,
                chains=len(tests),errors=errors,missing=list(chains))
