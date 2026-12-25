"""Source-bound decisions for straight stair edges and TL11 jambs (millimetres)."""
import math
import re
from collections import defaultdict
from rule_geometry import straight, walls_in, jamb, EPS


def stair_pairs(objects, layers, excluded, floors):
    from plan_spec_assembler import _in_floor_spec
    buckets=defaultdict(list)
    for x in layers:
        h=x['h']
        r=objects.get(h,{})
        if (h in excluded or x.get('type')!='AcDbLine' or x.get('layer')!='A-楼梯'
                or r.get('type')!='AcDbLine' or r.get('layer') not in ('0','A-楼梯')):
            continue
        geo=r.get('geometry') or {}
        if geo.get('visibleForPlot') is not True or not geo.get('a') or not geo.get('b'):
            continue
        ends=[geo['a'],geo['b']]
        if any(len(p)!=3 or abs(p[2])>1e-6 for p in ends) or math.dist(*ends)<.01:
            continue
        scope=[f['floor'] for f in floors if _in_floor_spec(r,f,single_floor=len(floors)==1)]
        if len(scope)!=1 or str(scope[0])!=str(x.get('view')):
            continue
        buckets[scope[0],r['layer'],r.get('aci'),tuple(round(z,5) for p in ends for z in p)].append((h,ends))
    result=[]
    for (floor,layer,_,_),group in buckets.items():
        if len(group)!=2:
            continue
        (a,p),(b,q)=sorted(group)
        if a!=b and max(math.dist(x,y) for x,y in zip(p,q))<1e-6:
            result.append(dict(keep=a,drop=b,ends=p,originalLayer=layer,targetLayer='A-楼梯',floor=floor))
    return result


def check_survivor(pair,src,dst):
    a,b=pair['keep'],pair['drop']
    def same(r,layer):
        return (r.get('type')=='AcDbLine' and r.get('visibleForPlot') is True and r.get('layer')==layer
            and len(r.get('vertices',[]))==2 and len(pair['ends'])==2 and
            all(len(p)>=2 and len(q)>=2 and math.dist(p[:2],q[:2])<1e-6
                and abs((p[2] if len(p)>2 else 0)-(q[2] if len(q)>2 else 0))<1e-6
                for p,q in zip(r['vertices'],pair['ends'])))
    return (a!=b and b not in dst and all(same(src.get(h,{}),pair['originalLayer']) for h in (a,b))
            and same(dst.get(a,{}),pair['targetLayer']))


def swing(g):
    if g.get('visibleForPlot') is False:
        return False
    return (g.get('type')=='AcDbArc' and bool(g.get('radius'))) or any(swing(x) for x in g.get('children',[]))


def jamb_targets(objects,plan,dec):
    """Produce measurements for all real swings. Only prepare an already adopted move."""
    walls=walls_in(objects)
    assignments=dec.get('openings',{}).get('dimensions',{})
    approved={r['handle']:r for r in dec.get('sourceChanges',[]) if r.get('approved') is True and r.get('operation')=='modify'}
    moves={x['handle']:x for x in plan.get('openingMoves',[])}
    results={}
    for cap in plan.get('captions',[]):
        h=cap['handle']
        obj=objects.get(h,{})
        if (cap.get('kind')!='door' or not re.fullmatch(r'M[0-9]+',cap.get('number') or '')
                or len(obj.get('grips',[]))<3 or not swing(obj.get('geometry') or {})):
            continue
        ends=[p[:2] for p in obj['grips'][1:3]]
        rec=jamb(ends,objects,walls)
        results[h]=dict(rec,endpoints=ends,mode='measure')
        adoption=assignments.get(h,{})
        if not adoption.get('adoptStandardJamb'):
            continue
        # A numeric standard alone is not an instruction to relocate an opening.
        shift=rec.get('suggestedDelta')
        if not shift or rec.get('reason') or rec.get('matches'):
            results[h]['mode']='no-change'
            continue
        target=[[p[i]+shift[i] for i in range(2)] for p in ends]
        check=jamb(target,objects,walls)
        if not (adoption.get('hostWallHandle')==rec['host'] and adoption.get('neighbour')==rec['neighbour']
                and adoption.get('delta')==shift and adoption.get('endpoints')==target
                and (adoption.get('reference') or adoption.get('recordFile'))
                and approved.get(h,{}).get('expected',{}).get('grips')
                and check.get('matches') and check.get('host')==rec['host']
                and check.get('neighbour')==rec['neighbour'] and cap.get('endpoints')==target
                and adoption.get('relatedComponentsReviewed') is True):
            results[h]['mode']='incomplete-adoption'
            continue
        expected=approved[h]['expected']['grips']
        if len(expected)<3 or [p[:2] for p in expected[1:3]]!=target:
            raise ValueError('门垛位移与逐樘冻结夹点不符 '+h)
        if h in moves and moves[h].get('delta')!=shift:
            raise ValueError('门垛位移与原有洞口位移冲突 '+h)
        if h not in moves:
            plan.setdefault('openingMoves',[]).append(dict(handle=h,delta=shift))
        results[h].update(mode='adopted',target=target)
    return results


def audit_pairs(audit,rows,src,emit,facts,repeats):
    proofs={x['drop']:x for x in facts.get('coincidentLines') or []}
    planned={x['drop']:x for x in audit.guard.get('coincidentLines',[])}
    report={};failed=[]
    for pair in repeats:
        a,b=(path.split(':')[0] for path in pair['paths'])
        pair['preserveReason']=('局部重叠' if pair['kind']=='partial' else
            '包含构件轮廓成员' if any(src[h]['type']!='AcDbLine' for h in (a,b)) else
            '需核用途、线型或关联')
        for h in (a,b):
            if h in planned and planned[h]['keep'] in (a,b):
                pair['action']=proofs.get(h,{}).get('outcome','no-receipt')
                if pair['action']=='compacted':
                    pair.pop('preserveReason',None)
    for h,p in planned.items():
        proof=proofs.get(h,{})
        state=proof.get('outcome','')
        matched=all(proof.get(k)==p[k] for k in ('keep','drop','originalLayer','targetLayer','ends'))
        ok=matched and ((state=='compacted' and check_survivor(p,src,audit.raw)
                 and audit.account.get('ledger',{}).get(h,{}).get('replacements')==[p['keep']])
                 or (state.startswith('retained-') and h in audit.model and p['keep'] in audit.model))
        report[h]=dict(keep=p['keep'],outcome=state,reopened=ok,ends=p['ends'])
        if not ok:
            failed.append(h)
    if report:
        emit('NC06 NC07','same-use-line-recheck',report,failed,
             '仅同用途整根直线，经原生关联、外观及三维端点复核后合并；独立重开核原位保留边。',receipt=True)
        for k in ('NC06','NC07'):
            for h,x in report.items():
                if x['outcome']=='compacted':
                    rows[k]['repairs'].append(dict(origin='automatic-source-line',attempt=1,objects=[h,x['keep']],
                        before=audit.guard.get('rootSourceSHA256'),after=audit.sha,receipt=facts['receiptSHA256'],
                        objectRecheck=x))
                    rows[k]['repairState']='automatic-unresolved' if failed else 'automatic-rechecked'


def check_furniture(audit,src,hits,current,emit):
    from rule_geometry import strokes
    from plan_detail_checks import same_geometry
    roots=sorted({x['source'] for x in hits+current})
    proof={}
    for h in roots:
        old=src[h];now=audit.model.get(h,{})
        if old['type']!='AcDbBlockReference' or audit.guard.get('layers',{}).get(h) not in ('A-家具','A-洁具、厨具'):
            continue
        def paths(obj):
            return {key:[a,b] for key,_,a,b in strokes(obj.get('lineworkProfile') or obj.get('geometry') or obj,h)}
        before,after=paths(old),paths(now)
        shift=[(v-u) for u,v in zip(old.get('blockPosition',[]),now.get('blockPosition',[]))]
        diff=[k for k in before if k not in after or len(shift)<2 or
              any(math.dist([p[0]+shift[0],p[1]+shift[1]],q)>EPS for p,q in zip(before[k],after[k]))]
        extra=sorted(after.keys()-before.keys())
        same=all(same_geometry(old.get(k),now.get(k)) for k in ('blockRotation','blockScale'))
        valid=bool(before and not diff and not extra and same)
        proof[h]=dict(block=old.get('blockName'),rotation=old.get('blockRotation'),scale=old.get('blockScale'),
            translation=shift,sourceSegments=len(before),finalSegments=len(after),changed=diff,extra=extra,
            sameTransformExceptTranslation=same,complete=valid,instancePaths=[r['path'] for r in hits if r['source']==h])
        for r in hits+current:
            if r['source']==h:
                r['memberRetained']=valid
                r['purpose']='已归层组件成员，保留并核对是否夹带旧描线'
    if proof:
        emit('NC14 QA07','component-path-continuity',proof,[h for h,x in proof.items() if not x['complete']],
             '核与门窗共线的已归层块实例全部直线成员、嵌套路径、旋转、比例及位移。不能据此排除源块夹带描线，未测任意变换。')


def face_matches(expected,actual):
    """Match both jamb sides, including multiple walls on the same face."""
    def near(a,b):
        return a==b or (a is not None and b is not None and abs(a-b)<=EPS)
    def sides(r):
        return {s['wall']:s for s in r.get('sides',[])}
    a,b=sides(expected),sides(actual)
    return (expected.get('host') is not None and expected.get('neighbour') is not None
        and all(expected.get(k)==actual.get(k) for k in ('host','neighbour','reason'))
        and all(near(expected.get(k),actual.get(k)) for k in ('width','face','edge','clearMM','standardMM'))
        and a.keys()==b.keys() and all(near(a[h][k],b[h][k]) for h in a for k in ('face','edge','clearMM')))


def check_apertures(audit,rows,src,emit,links):
    from plan_drawing_scope import dimension_matches
    from rule_geometry import walls_in
    checked={};leaves={};support={};issues=[];missing=[];jambs={}
    frozen=audit.guard.get('jambTargets',{})
    source_walls=walls_in(src) if frozen else {}
    model=audit.model
    walls=walls_in(model)
    changes={x['handle']:x['expected'] for x in audit.guard.get('changes',[])
             if x.get('operation')=='modify' and x.get('approved') is True}
    for cap in audit.b.get('captions',[]):
        h=cap['handle']
        old=src.get(h,{})
        if old.get('type')!='TDbOpening' or len(old.get('grips',[]))<3:
            continue
        new=model.get(h,{})
        if new.get('type')!='TDbOpening' or len(new.get('grips',[]))<3:
            missing.append(h)
            continue
        expected=changes.get(h,{})
        gp=expected.get('grips',old['grips'])
        actual=new['grips'][:3]
        ends=actual[1:3]
        rigid=len(gp)>=3 and all(math.dist(p[:2],q[:2])<=EPS for p,q in zip(gp[:3],actual))
        mid=math.dist(actual[0][:2],[(a+b)/2 for a,b in zip(*ends)][:2])<=EPS
        props=('openingWidth','openingHeight','openingWinSill','openingDoorSill')
        params={k:[expected.get(k,old.get(k)),new.get(k)] for k in props}
        params_ok=all(None not in pair and abs(pair[0]-pair[1])<=EPS for pair in params.values())
        label=new.get('openingLabel')==cap.get('number')
        checked[h]=dict(expected=gp[:3],actual=actual,centered=mid,position=rigid,
                        params=params,match=params_ok,number=new.get('openingLabel'),labelMatches=label)
        if not (rigid and mid and params_ok and label):
            issues.append(h)
        run=straight(*ends)
        if run:
            i,c,a,b=run
            hosts={k:model[k]['wallTotalWidth'] for k,(j,y,p,q) in walls.items() if j==i
                   and p<=a+EPS and q>=b-EPS and model[k]['bounds'][0][1-i]-EPS<=c<=model[k]['bounds'][1][1-i]+EPS}
            support[h]=dict(hosts=hosts,actualSpan=b-a,params=params,
                spanMatches=abs((b-a)-(new.get('openingWidth') or 0))<=EPS)
        if cap.get('kind')!='door':
            continue
        def shape(obj):
            origin=obj['grips'][0]
            return sorted((part['kind'],tuple(round(p[i]-origin[i],4) for i in (0,1)))
                          for part in obj.get('parts',[]) if part.get('visibleForPlot',True)
                          for k in ({'arc':('middle',),'line':('a','b')}.get(part.get('kind'),()))
                          if (p:=part.get(k)))
        x,y=shape(old),shape(new)
        leaves[h]=dict(unchanged=bool(x and x==y),arcs=sum(k=='arc' for k,_ in y),
                       before=len(x),after=len(y),referencePosition=rigid)
        bound=audit.guard.get('jambTargets',{}).get(h)
        if bound:
            measured=jamb(ends,model,walls)
            adopted=bound['mode']=='adopted'
            target=bound.get('target',bound['endpoints'])
            reference=jamb(target,src,source_walls) if adopted else bound
            tests=dict(position=len(target)==2 and rigid and mid and
                       all(math.dist(p[:2],q[:2])<=EPS for p,q in zip(target,ends)),
                       parameters=params_ok and label and support.get(h,{}).get('spanMatches',False),
                       swing=leaves[h]['unchanged'],faces=face_matches(reference,measured),
                       adoption=not adopted or (h in changes and measured.get('matches') is True
                           and measured.get('host')==bound.get('host')
                           and measured.get('neighbour')==bound.get('neighbour')))
            jambs[h]=dict(source=bound,reopened=measured,expectedPositionVerified=all(tests.values()),
                mismatches=[k for k,v in tests.items() if not v],
                disposition='adopted' if adopted else 'measure-only',number=cap.get('number'))
    for h in frozen.keys()-jambs.keys():
        jambs[h]=dict(source=frozen[h],reopened=None,expectedPositionVerified=False,
            mismatches=['missing-opening-or-caption'],disposition='unresolved')
    failures=issues+missing
    emit('R01','opening-position-and-endpoints',checked,failures,'逐樘核实读洞边、中心夹点与逐樘采用位置，未对轴网自动取整。')
    emit('NC03','opening-host-and-sill',support,[h for h in issues if h in support],
         '直洞口实测跨度、宿主墙厚、宽高和离地读数，组合门窗分段及节点另核。')
    ambiguous=[h for h,r in support.items() if len(r['hosts'])!=1 or not r['spanMatches']]
    if ambiguous and rows['NC03']['status']=='partial':
        rows['NC03'].update(status='pending',reviewObjects=ambiguous,reason='宿主或洞口有效跨度待核。')
    emit('C08','door-leaf-shape',leaves,[h for h,r in leaves.items() if not r['unchanged'] or not r['referencePosition']],
         '核门框相对线端、弧中点和中心夹点有无改变；不推断无弧门开向及节点做法。')
    emit('R03 TL11','jamb-on-reopen',jambs,[h for h,x in jambs.items() if not x['expectedPositionVerified']],
         '核门垛两侧与已冻结门位，非逐樘采用不得套用历史定位。未移动只证明原位保留。')
    for h,x in jambs.items():
        if x['source']['mode']=='adopted':
            rec=rows['TL11']
            rec['repairs'].append(dict(origin='adopted-jamb',objects=[h],attempt=1,
                before=audit.guard.get('rootSourceSHA256'),after=audit.sha,objectRecheck=x))
            rec['repairState']='automatic-unresolved' if rec['status']=='failed' else 'automatic-rechecked'
    dims={h:dimension_matches(model[h],d) for d in audit.b.get('dimensions',[])
          if (h:=links.get(d['key'])) and h in audit.dims and d.get('role')=='opening'}
    if dims and checked and audit.pdf:
        evidence=dict(openings=checked,chains=dims,pages=list(audit.pdf),outside=audit.outer.get('verified'))
        emit('R05 TL07','effective-opening-chains',evidence,failures+[h for h,v in dims.items() if not v],
            '核洞口、原生编号和外围洞口链实测点，绑定同版实打；未据此判面积、全部台阶及人工修改联动。',
            objects=list(checked)+list(dims))
    texts={}
    for k,r in src.items():
        if k in audit.ref or r['type'] not in ('AcDbText','AcDbMText','TDbText'):
            continue
        text=''.join(p.get('value','') for p in r.get('parts',[]) if p.get('kind')=='text')
        if not text:
            continue
        texts[k]=dict(layer=r['layer'],text=text,openingNote=bool(re.search(r'门|窗|洞口',text)),
                      retained=k in model,operation=audit.account.get('ledger',{}).get(k,{}).get('operation'))
    emit('NC05','source-note-disposition',texts,[h for h,t in texts.items() if t['openingNote'] and not t['operation']],
         '核源图独立文字的门窗说明及保留或替换去向。说明不参与原生参数赋值，未自动认定旧说明失效。')
