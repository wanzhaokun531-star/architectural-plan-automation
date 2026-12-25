"""Read-only verification of a .41 run against its source, installed release and reviewed draft."""
from pathlib import Path
from hashlib import sha256
import re
import json
from argparse import ArgumentParser
from collections import Counter

import pymupdf as pdf
from verify_phase_seven import compare, rows, read, table, require, digest
from verify_phase_ten import project_geometry
from plan_release_admission import verify_merged_print


def script_review(v,dest,skill):
    manifest=read(skill/'package-manifest.json')
    proc=[]
    boot=[]
    for trace in sorted(v.glob('trace-*')):
        require((trace/'finished').is_file() and not (trace/'monitor.log').read_text().strip(),'sampler')
        for row in map(json.loads,(trace/'children.jsonl').read_text('utf8').splitlines()):
            name=row['name'].lower()
            args=row['argv']
            if not args:
                continue
            label=''
            if name=='acad.exe':
                scr=next(x for x in args if x.lower().endswith('.scr'))
                snap=trace/(str(row['pid'])+'-'+Path(scr).name)
                require(digest(snap)==row['scriptSHA256'],'startup changed')
                text=snap.read_bytes().decode('mbcs')
                # Fingerprints of manually inspected local .41 bootstraps with just the session nonce replaced.
                normalized=text.replace(Path(scr).parent.name.split('-')[-1],'NONCE')
                require(sha256(normalized.encode()).hexdigest() in {
                    '0dc5540df4fe54a1d952ecd653bea64d01959cc384d6eed5fb9913e2f17e4f1c',
                    '7503a8039f90f355f0d00a97ec8b3ae0bc4b5e06a2f304e659d556061e50cdc2',
                    '3dce73c4a4b6c8cb9ce04315b7fd19ca12f33be670657f4ceaaa11d1790eb1bf',
                },'inspect new bootstrap '+scr)
                lines=[line for line in text.splitlines() if line.strip()]
                for line in lines[:-1]:
                    require(line.startswith(('(setenv "ACAD"', '(setvar "FILEDIA"', '(setvar "BACKGROUNDPLOT"',
                            '(setvar "QAFLAGS"', '(if (not (member "tch_kernal.arx"', '(arxload ',
                            '(setq sourceplanload (arxload ', '(progn (setq plancheckfile ',
                            '(progn (setq revcheckfile ', '(command "_.NETLOAD"')),line)
                require(not re.search(r'\((?:entmake\w*|entmod|entdel|vla-\w+|vl-cmdf|command(?! "_\.NETLOAD"))\b',text,re.I),'drawing command')
                require(lines[-1] in ('PLANREVIEWSESSION','SOURCEPLANSESSION'),lines[-1])
                label='正式宿主启动 '+lines[-1]
                session=Path(scr).parent
                archive=dest/(str(row['pid'])+'-isolation-final.json')
                evidence=session/'isolation-final.json'
                if evidence.is_file() and not archive.exists():
                    archive.write_bytes(evidence.read_bytes())
                final=read(archive)
                require(Path(final['session'])==session,'archive location')
                require(final['processId']==row['pid'] and not final['userCadTouched'] and
                        not final['inputDesktopChanged'] and final['workerExited'],'worker')
                boot.append([row['pid'],session.name,Path(scr).name,lines[-1],final['workerExitCode'],
                             final['nativeQuitConfirmed'],final['forcedTermination'],row['scriptSHA256']])
            elif '-c' in args and name in ('python.exe','pythonw.exe'):
                require(args[args.index('-c')+1].strip() in (skill/'native/runtime_preflight.py').read_text('utf8'),'inline')
                label='运行预检的依赖导入检查'
            elif name=='cmd.exe':
                require('aaa_starta.bat' in ' '.join(args).lower(),'unexpected cmd '+str(args)[:120])
                label='TranSketch 已安装语音唤醒服务启动批处理'
            else:
                scripts=[Path(x) for x in args if x.lower().endswith(('.py','.ps1','.cmd','.bat','.lsp'))]
                require(len(scripts)==1,'unexpected script '+str(args)[:120])
                script=skill/scripts[0]
                key=script.resolve().relative_to(skill.resolve()).as_posix()
                require(digest(script)==manifest[key],key)
                label=key
            proc.append([trace.name,row['pid'],row['parent'],name,label])
    table(dest,'启动文件.csv','进程 会话 文件 入口 退出码 正常退出 强制收尾 启动文件摘要',boot)
    table(dest,'调用清单.csv','阶段 进程 父进程 名称 脚本或用途',proc)
    return boot


def check(root,skill,prior,original):
    v=root/'verify'
    dest=root/'核查'
    dest.mkdir(exist_ok=True)
    boot=script_review(v,dest,skill)
    print('CAD exits',Counter(r[4] for r in boot))
    pkg=read(skill/'PACKAGE-INFO.json')
    files=read(skill/'assets/release-locks/default.json')['files']
    require(all(digest(skill/k)==h for k,h in files.items()),'installed lock')
    bundle=v/'bundle'
    assembly=read(bundle/'assembly-receipt.json')
    intake=read(v/'intake/intake-run-receipt.json')
    survey=Path(intake['surveyJson'])
    survey_receipt=read(survey.parent/'receipt.json')
    source=digest(original)
    require(survey.is_relative_to(v/'intake') and survey==Path(assembly['surveyJson']) and
            source==intake['sourceSHA256']==assembly['sourceSHA256']==survey_receipt['sourceSHA256']
            ==digest(Path(survey_receipt['source'])) and
            digest(survey)==survey_receipt['products']['survey.json'] and
            digest(survey.parent/'receipt.json')==intake['surveyReceiptSHA256'],'fresh source')
    qa,=list((v/'qa').glob('audit-*'))
    current=read(qa/'review.json')
    for folder in (v/'write',v/'qa'):
        path,=folder.rglob('release.json' if folder.name=='write' else 'release-*.json')
        lock=read(path)
        require(lock['files']==files and Path(lock['selected'])==skill and lock['sourceSHA256']==source,'runtime')
        if folder.name=='write':
            require(Path(lock['inputs']['acModel']['path'])==survey,'survey origin')
    dwg=Path(current['drawing'])
    receipt=read(Path(str(dwg)+'.assembly.json'))
    require(digest(dwg)==current['drawingSHA256']==receipt['drawingSHA256'] and
            assembly['reviewBasisSHA256']==digest(bundle/'review-basis.json')==current['basisSHA256'],'output')
    steps=[Path(x['path']) for x in receipt['steps']]
    writer,numbers,columns=steps
    require(all(digest(Path(t['path']))==t['sha'] for t in receipt['steps']),'step receipt SHA')
    batches=read(numbers)['batches']
    paths=[numbers.parent/f'batch-{i+1}'/'receipt.json' for i in range(len(batches))]
    require(all(digest(p)==x['receiptSHA256'] for p,x in zip(paths,batches)),'caption receipt')
    expected=source
    ledger=[]
    sessions=set()
    def verify_worker(path):
        doc=read(path)
        require(doc['workerSHA256']==pkg['sourcePlanSHA256'] and
                doc['levelWorkerSHA256']==pkg['sourcePlanLevelSHA256'],'native module')
        sessions.add(Path(doc['session']).name)
        return doc
    verify_worker(survey.parent/'receipt.json')
    require(read(bundle/'plan.json')['captionBatchSize']==16,'project schedule')
    sizes=[]
    for p in [writer,*paths,columns]:
        step=verify_worker(p)
        step_out=step['products']['candidate.dwg']
        require(step['sourceSHA256']==expected and step_out==digest(p.parent/'candidate.dwg'),'broken DWG chain')
        require((p.parent/'module-readback.sha256').read_text('utf-8-sig').strip().upper()==pkg['sourcePlanSHA256'],'DLL')
        if p==writer:
            require(step['resourceSHA256']['plan.json']==digest(p.parent.parent/'prepared-plan.json'),'prepared plan')
            require(step['resourceSHA256']['depth-titleblock-0.dwg']==read(root/'project/inputs.json')['sourcePolicy']['frameSHA256'],'frame')
        if p in paths:
            sizes.append(len(read(p.parent/'renumbered.json')))
        ledger.append([p.parent.name,step['mode'],expected,step_out,step['workerSHA256'],step['session']])
        expected=step_out
    require(expected==digest(dwg) and sizes==[16,16,14],'DWG or caption totals')
    table(dest,'逐步写图.csv','步骤 模式 输入DWG 输出DWG 模块摘要 会话',ledger)
    require(verify_worker(qa/'stair-reopen/receipt.json')['sourceSHA256']==expected,'stair source')
    for sub in ('read-0','p0-original','plots'):
        doc=read(qa/sub/'result.json')
        require(doc['sourceSHA256']==(source if sub=='p0-original' else expected) and
                doc['moduleSHA256']==pkg['drawingReviewSHA256'],'readback '+sub)
        sessions.add(Path(read(qa/sub/'isolation-final.json')['session']).name)
    require(sessions=={b[1] for b in boot if b[4]==0},'session coverage')
    retries=[]
    for pid,session,_,_,code,quit_ok,forced,_ in boot:
        if code==0:
            require(quit_ok and not forced,'unclean successful session')
            continue
        rec=read(dest/(str(pid)+'-isolation-final.json'))
        rejected=Path(rec['session'])/'step-001'
        before=digest(rejected/'work.dwg')
        after=digest(rejected/'candidate.dwg')
        accepted,=[row for row in ledger if row[2]==before]
        require(code==70 and forced and session not in sessions and after not in
                {value for row in ledger for value in row[2:4]},'failed output reuse')
        retries.append([pid,accepted[0],before,after,accepted[3],accepted[5]])
    table(dest,'异常重试.csv','异常进程 重跑环节 共用输入摘要 弃用输出摘要 采用输出摘要 成功会话',retries)
    p0=read(qa/'p0-independent.json')
    require(current['verified'] and not current['issues'] and p0['verified'] and
            current['paperCollision']['status']=='已通过' and not current['releaseAdmission']['canPublish']
            and current['releaseState']=='rejected' and not current['allRulesPassed'],'draft-only')
    require(p0['surveySHA256']==digest(survey) and p0['drawingSHA256']==expected,'P0 source')
    require(set(x['code'] for x in current['pendingItems'])=={'项目编号待核','报建面积','设备安装','栏板及屋面'},'scope')
    compare(prior,qa,dest,bundle)
    model=rows(qa/'read-0')
    require(model==rows(prior/'read-0') and len(model)==518,'model differs')
    walls=read(qa/'walls/storey-wall-height-readback.json')
    heights=read(qa/'plotted-caption-heights.json')
    require(walls['verified'] and walls['outputSHA256']==expected and len(walls['walls'])==82 and
            heights['drawingSHA256']==expected and len(heights['captions'])==46,'walls/captions')
    ac=read(qa/'indoor-ac-check.json')
    require(ac['drawingSHA256']==expected and not ac['issues'] and len(read(qa/'indoor-ac-print.json'))==11,'AC')
    project_geometry(dest,model,{t['handle']:t for t in read(survey)['objects']},
                     read(bundle/'review-basis.json')['constructionDepth'],read(root/'project/inputs.json'))
    merged=current['formalArtifacts']['mergedPDF']
    require(digest(qa/merged['name'])==merged['sha256'],'merged PDF')
    verify_merged_print(qa/merged['name'],qa/'plots',current['layouts'])
    diff=[]
    for index,layout in enumerate(current['layouts'],1):
        filename=f'sheet-{index}.pdf'
        with pdf.open(qa/'plots'/filename) as new,pdf.open(prior/'plots'/filename) as old:
            x,y=[d[0].get_pixmap(dpi=300,colorspace=pdf.csGRAY) for d in [new,old]]
            require(x.samples==y.samples and x.width==y.width,'plot differs '+layout)
            diff.append([layout,x.width,x.height,0,digest(qa/'plots'/filename)])
    table(dest,'实打对比.csv','布局 像素宽 像素高 变化像素数 本次分幅摘要',diff)
    print('Verified',pkg['packageVersion'],len(model),len(files),sizes,expected)


if __name__=='__main__':
    ap=ArgumentParser()
    for name in ('root','skill','prior','original'):
        ap.add_argument(name,type=Path)
    check(**vars(ap.parse_args()))
