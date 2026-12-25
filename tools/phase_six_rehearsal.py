"""Assemble an isolated evaluation payload from tracked files; never target installed skills."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
import shutil

ROOT=Path(__file__).resolve().parents[1]
SKILL=ROOT/'skills'/'architectural-plan-automation'
sys.path.insert(0,str(SKILL/'native'))
import plan_runtime_identity as rt


def require(cond,reason):
    if not cond:
        raise ValueError(reason)


def dump(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n','utf8',newline='\n')


def tracked():
    return set(subprocess.check_output(['git','-c','core.quotepath=false','ls-files','-z'],
                                      cwd=SKILL).decode().rstrip('\0').split('\0'))


def stamp(base):
    info=rt.read(base/'PACKAGE-INFO.json')
    require(info['packageContentSHA256']==rt.package_content_digest(base),'base .41')
    ver='2026.12.23.41-phase6-eval'
    files=rt.registered_files(SKILL,SKILL/'assets/release-locks/default.json',ver)
    names=tracked()-{'PACKAGE-INFO.json','package-manifest.json'}
    require(set(files)<=names and all(not k.startswith(('host/local-fonts','host/machine')) for k in names),'tracked')
    manifest={k:rt.digest(SKILL/k) for k in sorted(names)}
    require(set(rt.read(base/'package-manifest.json'))<=names,'dropped file')
    dig=rt.package_content_digest(SKILL)
    rt.verify_version_content_uniqueness(ver,dig,{info['packageVersion']:info['packageContentSHA256']})
    dump(SKILL/'package-manifest.json',manifest)
    info.update(packageVersion=ver,version='v'+ver,packagedAt=datetime.now().astimezone().isoformat(timespec='seconds'),
                localBaseVersion=info['packageVersion'],basePackageSHA256=info['packageContentSHA256'],
                localBaseRevision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                upstreamRevision=subprocess.check_output(['git','rev-parse','origin/main'],cwd=ROOT,text=True).strip(),
                packageContentSHA256=dig,manifestFileCount=len(manifest),runtimeCodeChanged=True,
                changesForPackaging=['图纸生成及原生重开更新','检测到业务冲突时保留带警示诊断图','仅限隔离验证'],
                validationScope='本地评估，未签发。按本次同版验证报告逐项判断。')
    for k,p in [('sourcePlanSHA256','tools/SourcePlan.dll'),('drawingReviewSHA256','tools/PlanDrawingReview.dll'),
                ('sourcePlanLevelSHA256','tools/SourcePlanLevel.arx'),('ownedHostHelpersSHA256','host/controller/OwnedHostHelpers.dll')]:
        info[k]=files[p]
    dump(SKILL/'PACKAGE-INFO.json',info)


def stage(base,target):
    manager=(base.parent/'Manage-PlanRC.py').read_text('utf-8-sig')
    old=rt.read(base/'PACKAGE-INFO.json')['packageVersion']
    new=rt.read(SKILL/'PACKAGE-INFO.json')['packageVersion']
    require(old=='2026.12.23.41-rc-local' and new.endswith('-eval'),'version')
    idx=json.loads(manager.split('INDEX=',1)[1].split('OLD,NEW=',1)[0])[old]
    for k,h in idx.items():
        require(rt.digest(base/k)==h,k)
    data=rt.read(SKILL/'package-manifest.json')
    require(tracked()==set(data)|{'package-manifest.json','PACKAGE-INFO.json'},'file set')
    require(all(rt.digest(SKILL/k)==h for k,h in data.items()),'manifest')
    require(rt.package_content_digest(SKILL)==rt.read(SKILL/'PACKAGE-INFO.json')['packageContentSHA256'],'lock')
    target.mkdir(parents=True)
    dest=target/SKILL.name
    index={old:idx,new:{}}
    for k in sorted(tracked()):
        path=dest/k
        path.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(SKILL/k,path)
        index[new][k]=rt.digest(path)
    code=manager[:manager.index("VERSION=")]+f'VERSION={new!r}\nPRIOR={old!r}\nINDEX='
    code+=json.dumps(index,ensure_ascii=False,indent=2)+'\n'+manager[manager.index('OLD,NEW='):]
    (target/'Manage-PlanRC.py').write_text(code,'utf8')
    print(new,len(index[new]),rt.package_content_digest(dest))


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('base',type=Path)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--stamp',action='store_true')
    mode.add_argument('--stage',type=Path)
    args=cli.parse_args()
    if args.stamp:
        stamp(args.base)
    else:
        stage(args.base,args.stage)
