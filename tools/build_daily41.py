"""Build the local .41 integrated package from Git. Staging never writes to installed skills."""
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
    ver='2026.12.24.41-daily.8'
    files=rt.registered_files(SKILL,SKILL/'assets/release-locks/default.json',ver)
    names=tracked()-{'PACKAGE-INFO.json','package-manifest.json'}
    require(set(files)<=names and all(not k.startswith(('host/local-fonts','host/machine')) for k in names),'tracked')
    manifest={k:rt.digest(SKILL/k) for k in sorted(names)}
    require(set(rt.read(base/'package-manifest.json'))<=names,'dropped file')
    dig=rt.package_content_digest(SKILL)
    rt.verify_version_content_uniqueness(ver,dig,{info['packageVersion']:info['packageContentSHA256']})
    dump(SKILL/'package-manifest.json',manifest)
    info.update(rulesEffectiveDate='2026-12-24',packageVersion=ver,version='v'+ver,packagedAt=datetime.now().astimezone().isoformat(timespec='seconds'),
                localBaseVersion=info['packageVersion'],basePackageSHA256=info['packageContentSHA256'],
                localBaseRevision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                upstreamRevision=subprocess.check_output(['git','rev-parse','origin/main'],cwd=ROOT,text=True).strip(),
                packageContentSHA256=dig,manifestFileCount=len(manifest),runtimeCodeChanged=True,ruleValuesChanged=True,
                changesForPackaging=['满宽梯间与受限侧廊、机背支承与跨柜管线、原生字位、入口复核','轴号成对避让、短尺寸按碰撞避让、梯间及到达面检查','单跑示意梯重建、复合书房、默认尺寸、挑空栏杆中心线及改宽后门垛','主体编号柱共用受管进程，独立重开并合并枚举实打','逐樘拓扑、静态洁具、暂定高差与同版字形净距复核','图名按国标和 -宋体生成，模型及布局原生读回核对','检测到业务冲突时保留带警示诊断图','保留跨层机位校验，增加原生梯段与名称、门垛双侧复核、三门号排版及无人询问生产'],
                validationScope='本机日常 .41 合并修订。软件部署、项目核对和正式签发分别判定。')
    for k,p in [('sourcePlanSHA256','tools/SourcePlan.dll'),('drawingReviewSHA256','tools/PlanDrawingReview.dll'),
                ('sourcePlanLevelSHA256','tools/SourcePlanLevel.arx'),('ownedHostHelpersSHA256','host/controller/OwnedHostHelpers.dll')]:
        info[k]=files[p]
    dump(SKILL/'PACKAGE-INFO.json',info)


def stage(base,target):
    manager=(base.parent/'Manage-PlanRC.py').read_text('utf-8-sig')
    old=rt.read(base/'PACKAGE-INFO.json')['packageVersion']
    new=rt.read(SKILL/'PACKAGE-INFO.json')['packageVersion']
    require(old=='2026.12.24.41-daily.7' and new=='2026.12.24.41-daily.8','version')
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
