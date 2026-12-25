"""Repeated TRStair must end a session. Never follow it with caption edits."""
import os
from pathlib import Path


def after_stairs(workspace,folder,source,assets,spec,run_steps,packed_head=None):
    import source_plan_host as host
    lock=Path(os.environ['PLAN_DRAW_RELEASE_LOCK'])
    pinned={Path(p):host.digest(p) for p in [lock,source,*(
        a[0] if isinstance(a,(tuple,list)) else a for a in assets)]}
    n=sum(bool(r.get('newNumber')) for r in spec['captions'])
    schedule=folder/'opening-numbers'
    targets=[schedule] if n<=host.CAPTION_SINGLE_LIMIT else [schedule/'batch-1',schedule/'batch-2']
    expected=[('captions',t) for t in targets]
    for key,name in [('columnReplacements','native-columns'),('elevationTextMoves','native-elevations')]:
        if spec.get(key):
            expected.append(('repair',folder/name))
    checks=[]
    writer=folder/'writer'
    head=[]
    cad=None
    joined=bool(packed_head and host.flights_last(spec))

    def guard():
        if any(host.digest(p)!=sha for p,sha in pinned.items()):
            raise ValueError('后处理前原图、版本锁、材料或阶段保存点已变更')

    def execute(action,current,target,extra):
        i=len(checks)
        guard()
        if (i>=len(expected) or expected[i]!=(action,target) or not head
                or host.digest(current)!=head[-1]):
            raise ValueError('后处理步骤次序或原图链不符')
        path=cad._execute_one(action,current,target,extra)
        rec=host.read(path)
        dwg=target/'candidate.dwg'
        sha=host.digest(dwg)
        if (rec['session']!=str(cad.session) or rec['mode']!=action
                or rec['sourceSHA256']!=head[-1] or rec['products'][dwg.name]!=sha):
            raise ValueError('后处理输出与回执不符')
        pinned.update({dwg:sha,path:host.digest(path)})
        head.append(sha)
        checks.append(target)
        return path

    def step(action,current,target,extra):
        nonlocal cad
        if not head:
            guard()
            if (action,current,target)!=('write',source,writer):
                raise ValueError('楼梯必须首先独立写图')
            if packed_head:
                intake,close=packed_head
                if intake.workspace!=Path(workspace).resolve() or intake.step_count!=3 or intake.closed:
                    raise ValueError('体检与写图的宿主不一致')
                if joined:
                    cad=intake
                    cad.generation_sequence=True
                path=intake.execute(action,current,target,extra)
                if not joined:
                    close()
                    host._seal_step(intake,target,1,partitionedWrite=True)
            else:
                path=host.run_generation_step(workspace,action,current,target,extra)
            guard()
            dwg=writer/'candidate.dwg'
            head.append(host.digest(dwg))
            pinned.update({dwg:head[-1],path:host.digest(path)})
            return path
        if cad is None:
            cad=host.SourcePlanSession(workspace)
            cad.generation_sequence=True
            stack.enter_context(cad)
        return host._run_plan_steps(action,current,target,extra,execute,isolated_once=execute)

    from contextlib import ExitStack
    with ExitStack() as stack:
        result=run_steps(step)
        if len(checks)!=len(expected):
            raise ValueError('后处理保存点不完整')
    if joined:
        packed_head[1]()
        checks.insert(0,writer)
    guard()
    for target in checks:
        host._seal_step(cad,target,1,sequenceLength=len(checks),**({'flightsLast':True} if joined else {'afterStairs':True}))
    return result
