"""Prepare a separate drawing only for complete, unambiguous floor partitions."""
import math
from plan_runtime_identity import digest


def packing(source,rows,zones):
    groups=[]
    seen=set()
    boxes=[]
    for zone in zones:
        x,y,u,v=zone['bounds']
        dx,dy=zone['displacement']
        if x>=u or y>=v or not all(map(math.isfinite,(x,y,u,v,dx,dy))):
            raise ValueError('无效图幅包络')
        handles=[]
        for r in rows:
            a,b=r['bounds']
            if x<=a[0]<=b[0]<=u and y<=a[1]<=b[1]<=v:
                if r['handle'] in seen:raise ValueError('重复分幅 '+r['handle'])
                handles.append(r['handle'])
                seen.add(r['handle'])
        if not handles:raise ValueError('空分幅')
        groups.append(dict(handles=handles,displacement=[dx,dy]))
        frame=zone.get('targetFrame')
        if frame:
            for a,b,c,d in boxes:
                if min(c,frame[2])>max(a,frame[0]) and min(d,frame[3])>max(b,frame[1]):
                    raise ValueError('目标图框仍重叠')
            boxes.append(frame)
    if len(seen)!=len(rows):raise ValueError('源对象跨图幅或遗漏，禁止拆移')
    sha=digest(source)
    return dict(originalSHA256=sha,inputSHA256=sha,floorPacking=groups)


def compare(source,before,after,job,*,cabinets=None):
    if job['originalSHA256']!=digest(source):raise ValueError('原图变化')
    current={r['handle']:r for r in after}
    shifts={h:g['displacement'] for g in job['floorPacking'] for h in g['handles']}
    if cabinets or job.get('cabinetGroups'):
        groups=job.get('cabinetGroups',[])
        if sorted((cabinets or {}).values())!=sorted(groups):
            raise ValueError('柜体组与本轮清单不符')
        members=[h for group in groups for h in group]
        if len(set(members))!=len(members) or not set(members)<=shifts.keys():
            raise ValueError('重复或未登记柜体构件')
        roots={r['handle']:r for r in before}
        for h,group in cabinets.items():
            block=current.pop(h)
            if (h in shifts or block['type']!='AcDbBlockReference'
                    or len(block['geometry']['children'])!=len(group)
                    or len({tuple(shifts[k]) for k in group})!=1):
                raise ValueError('柜体组跨分幅或重开对象异常 '+h)
            for i,fn in enumerate((min,max)):
                for axis in (0,1):
                    edge=fn(roots[k]['bounds'][i][axis]+shifts[k][axis] for k in group)
                    if abs(block['bounds'][i][axis]-edge)>.1:
                        raise ValueError('柜体组重开边界异常 '+h)
        members=set(members)
        before=[r for r in before if r['handle'] not in members]
        for h in members:
            del shifts[h]
    if len(current)!=len(before) or len(after)!=len(current)+len(cabinets or {}) or set(current)!=set(shifts):
        raise ValueError('分幅重开句柄不完整')
    errors=[]
    for r in before:
        h=r['handle']
        z=current[h]
        dx,dy=shifts[h]
        if any(r.get(k)!=z.get(k) for k in ('type','layer','wallTotalWidth','wallHeight','openingWidth','openingHeight')):
            errors.append((h,'属性'))
        for key in ('bounds','grips'):
            a,b=r.get(key,[]),z.get(key,[])
            if len(a)!=len(b) or any(math.dist([p[0]+dx,p[1]+dy],q[:2])>.1 or p[2:]!=q[2:] for p,q in zip(a,b)):
                errors.append((h,key))
    return errors


def intake_partitioned(source, directory, zones, *, expected_sha, cabinet_groups=(), workspace=None, prepare_candidate=None, **inputs):
    """One leased host, three separate document copies. Only the final check seals the set."""
    from pathlib import Path
    from plan_runtime_identity import read, write_new
    from plan_intake_binding import read_and_verify_intake_run_receipt
    from plan_source_intake import run_intake
    from source_plan_host import SourcePlanSession
    source, directory = Path(source).resolve(strict=True), Path(directory).resolve()
    if digest(source) != expected_sha:
        raise ValueError('分幅依据与本次原图不符')
    raw, pack, start = (directory/k for k in ('raw','pack','start'))
    spec = directory/'project-repair.json'
    candidate = pack/'candidate.dwg'
    if any(path.exists() for path in (raw, pack, start, spec, directory/'packing-check.json')):
        raise FileExistsError('分幅体检须使用新路径')
    from contextlib import ExitStack
    from time import monotonic
    started=monotonic()
    with ExitStack() as lease:
        cad=lease.enter_context(SourcePlanSession(workspace))
        def survey(src, folder, sha, **options):
            run_intake(src, folder, workspace, _session=cad, **options)
            proof = read_and_verify_intake_run_receipt(folder, expected_source_sha=sha)
            if read(proof['surveyReceiptPath'])['session'] != str(cad.session):
                raise ValueError('分幅体检会话不符')
            return read(proof['surveyJson'])['objects']

        before = survey(source, raw, expected_sha, **inputs)
        job = packing(source,before,zones)
        if cabinet_groups:
            job['cabinetGroups'] = list(cabinet_groups)
        write_new(spec,job)
        spec_sha = digest(spec)
        path = cad.execute('repair', source, pack, [spec])
        receipt = read(path)
        sha = digest(candidate)
        if (receipt['sourceSHA256'] != expected_sha or receipt['mode'] != 'repair'
                or receipt['session'] != str(cad.session) or receipt['products']['candidate.dwg'] != sha
                or receipt['resourceSHA256'][spec.name] != spec_sha
                or receipt['products']['repair-summary.json'] != digest(pack/'repair-summary.json')):
            raise ValueError('分幅输入输出或回执不一致')
        after = survey(candidate, start, sha)
        cabinets = read(pack/'repair-summary.json').get('cabinets') or {}
        errors = compare(source,before,after,job,cabinets=cabinets)
        if errors:
            raise ValueError('分幅重开几何或属性变化 '+str(errors[:8]))
        output=None
        if prepare_candidate:
            # Only provisional data may be used inside this lease. Seal after QUIT.
            bundle,work=prepare_candidate(dict(rawSHA256=expected_sha,packedSHA256=sha,session=str(cad.session),errors=[]))
            if digest(source)!=expected_sha or digest(candidate)!=sha or digest(spec)!=spec_sha:
                raise ValueError('装配期间分幅输入变化')
            if monotonic()-started>cad.timeout_seconds/2:
                lease.close()  # slow preparation leaves too little time for another native operation
            output=_candidate(cad,lease.close,candidate,Path(bundle),Path(work))
    if digest(source)!=expected_sha or digest(candidate)!=sha or digest(spec)!=spec_sha:
        raise ValueError('分幅退出前后指纹变化')
    proof = dict(rawSHA256=expected_sha, packedSHA256=sha, rawObjects=len(before), packedObjects=len(after),
                 mapped=len(after)-len(cabinets), cabinets=cabinets, errors=errors, session=str(cad.session),
                 files={p.relative_to(directory).as_posix():digest(p) for p in
                        (raw/'intake-run-receipt.json', spec, path, start/'intake-run-receipt.json')})
    if output:proof.update(output=str(output),outputSHA256=digest(output))
    write_new(directory/'packing-check.json',proof)
    return proof


def _candidate(cad,close,source,bundle,work,*,survey_receipt=None):
    """Bound, synchronous candidate only. Publication always requires independent review."""
    import os,uuid
    from plan_release_admission import protect_candidate_path
    from plan_runtime_identity import begin,verify,verify_generation_hosts,write_new
    from source_bound_draw import generate
    protect_candidate_path(work)
    if any(k in os.environ for k in ('PLAN_DRAW_RELEASE_LOCK','PLAN_DRAW_RELEASE_SHA')):
        raise ValueError('不可嵌套发行作业')
    plan,basis=bundle/'plan.json',bundle/'review-basis.json'
    job=work/'release-runs'/uuid.uuid4().hex
    target=job/'publication'/'candidate.dwg'
    target.parent.mkdir(parents=True)
    lock=job/'release.json'
    pinned=begin(cad.skill,source,'generate',lock,cad.machine,allow_route=False,
                 actual_inputs=(('planSpec',plan),('reviewBasis',basis)),basis_directory=bundle)
    if survey_receipt is not None:
        from plan_runtime_identity import read
        rec=read(survey_receipt)
        if (cad.closed or cad.step_count!=1 or rec['mode']!='survey' or rec['session']!=str(cad.session)
                or rec['sourceSHA256']!=digest(source) or rec['products']['survey.json']!=digest(survey_receipt.parent/'survey.json')):
            raise ValueError('不能接续其他来源或其他进程的体检')
        cad.intake_receipt=(survey_receipt,digest(survey_receipt))
    if not cad.closed and (cad.step_count!=(1 if survey_receipt is not None else 3) or digest(cad.staged_dll)!=pinned['files']['tools/SourcePlan.dll']
            or digest(cad.staged_level)!=pinned['files']['tools/SourcePlanLevel.arx']):
        raise ValueError('分幅宿主模块或步骤不符')
    os.environ.update(PLAN_DRAW_RELEASE_LOCK=str(lock),PLAN_DRAW_RELEASE_SHA=digest(lock))
    try:
        generate(source,plan,basis,target,work,basis_directory=bundle,packed_head=None if cad.closed else (cad,close))
        verify_generation_hosts(lock,work)
        verify(lock)
        write_new(job/'staged-candidate.json',dict(stage='candidate',independentFinalReviewPending=True,
                  lockSHA256=digest(lock),drawingSHA256=digest(target),basisSHA256=digest(basis),
                  loadsSHA256=digest(job/'native-loads.json')))
        return target
    finally:
        os.environ.pop('PLAN_DRAW_RELEASE_LOCK',None)
        os.environ.pop('PLAN_DRAW_RELEASE_SHA',None)
