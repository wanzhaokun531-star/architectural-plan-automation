"""Read only the current drawing's checked receipts. Never invoke native commands."""
from collections import Counter
from math import isclose
from pathlib import Path, PureWindowsPath
import re
import struct

from plan_runtime_identity import digest, read
from plan_source_intake import parse_list_opening
from rule_axis_scope import report
from rule_sheet_evidence import measurement


def diagnostic(issue):
    """Preserve the native code, detail and target. Advice is not a repair decision."""
    code = str(issue.get('check') or '')
    detail = str(issue.get('detail') or '')
    obj = str(issue.get('object') or '')
    if code == 'source-object' and detail.startswith('源对象类型变化'):
        kind, action = '对象类型', '核对源图及替代件的原生类型和替换依据。'
    elif code == 'source-object':
        kind, action = '源对象核账', '核对原句柄、保留或替换清单及重开对象，先查已登记的重复线去向。'
    elif code in ('p0-source-proof','source-mismatch','cache-mismatch') or '指纹不符' in detail:
        kind, action = '来源凭据', '比对本次源图、测读与回执指纹，改用同源凭据后复核。'
    elif code == 'document-modified' or 'DBMOD' in detail:
        kind, action = '文档状态', '检查工作副本的未保存修改，保留修改并核定采用版本。'
    elif code == 'stair-route-or-design':
        kind, action = '楼梯衔接', '按相邻楼层核对上下行端、平台、可通行门洞和实际高差。'
    elif code == 'stair-auxiliary-unresolved':
        kind, action = '楼梯几何', '对照实测净长、各段高差与转角依据核定梯段，保留原设计。'
    elif code == 'p0-design-decision-pending':
        kind, action = '项目设计待核', '按所列部位核对项目确认单，未确认参数保持待核。'
    elif code in ('depth-spec-incomplete','parameter-missing'):
        kind, action = '参数缺项', '核对该部位的必填参数及其项目依据。'
    elif 'resource' in code or 'font' in code:
        kind, action = '资源缺项', '核对本次锁定的字体、模板与资源清单。'
    else:
        kind, action = '专项复核', '按检查码和对象回查对应专项的原始读回。'
    fields = [code, obj, detail]
    encoding = all(not any(c in text for c in ('\ufffd','\x00')) and
                   text.encode('utf-8', errors='replace').decode('utf-8') == text for text in fields)
    if not encoding:
        action = '按原始日志的实际编码重新读取，核对检查码和对象后再处理。'
    return dict(check=code, object=obj, view=issue.get('view'), detail=detail, category=kind,
                nextAction=action, textIntact=encoding, complete=bool(code.strip() and detail.strip()))


def diagnostic_line(item):
    fields = [item['check'], item['category'], item['object'], item['detail'], item['nextAction']]
    return '　'.join(str(x) for x in fields if x)


def check_diagnostics(rows, audit, emit):
    details, seen, errors, unclear = [], set(), [], []
    for group in (audit.result, audit.p0, audit.depth):
        for issue in group.get('issues') or []:
            item = diagnostic(issue)
            identity = (item['check'],item['object'],item['detail'],str(item['view']))
            if identity in seen:
                continue
            seen.add(identity)
            key = item['check'] + '/' + item['object']
            if not item['textIntact']:
                errors.append(key)
            if not item['complete'] or item['category']=='专项复核':
                unclear.append(key)
            details.append(item)
    if details:
        report(rows,emit,'T06','diagnostic-readback',
               dict(items=details, categories=dict(Counter(x['category'] for x in details))),
               [x['object'] or x['check'] for x in details], errors, unclear,
               '检查现有诊断码、对象、UTF-8 回读和处理建议。未模拟其他宿主故障，未代替设计确认。')


def x64(path):
    with path.open('rb') as f:
        if f.read(2) != b'MZ':
            return False
        f.seek(60)
        offset = f.read(4)
        if len(offset) != 4:
            return False
        f.seek(struct.unpack('<I',offset)[0])
        return f.read(6) == b'PE\x00\x00\x64\x86'


def owned_receipt(folder, receipt, proofs):
    marker = folder/'owned-step.json'
    if not marker.is_file():
        return None
    stamp = read(marker)
    proofs[str(marker)] = digest(marker)
    for key,name in (('launchSHA256','isolation-host-receipt.json'),
                     ('shutdownSHA256','isolation-final.json'),('nativeReceiptSHA256',receipt)):
        path = folder/name
        if not path.is_file():
            return None
        if digest(path) != stamp.get(key):
            raise ValueError('宿主回执指纹不符 '+str(path))
        proofs[str(path)] = stamp[key]
    launch, close = (read(folder/name) for name in ('isolation-host-receipt.json','isolation-final.json'))
    if not all(launch.get(k) and launch[k]==close.get(k) for k in ('nonce','processId','session')):
        raise ValueError('宿主启动与退出身份不符 '+str(folder))
    return dict(release=stamp.get('releaseSHA256'), nonce=launch['nonce'], executable=launch.get('executable'),
                receipt=stamp['nativeReceiptSHA256'], source=stamp.get('sourceSHA256'),
                normal=close.get('nativeQuitConfirmed') is True and close.get('forcedTermination') is False
                and close.get('workerExitCode')==0 and close.get('userCadTouched') is False)


def host_checks(rows, audit, capture, proofs, emit):
    phases = {'original':(audit.path/'p0-original', audit.guard.get('rootSourceSHA256')),
              'reopened':(capture,audit.sha), 'plotted':(audit.plots,audit.sha)}
    if not audit.pdf or not phases['original'][1]:
        return
    sessions = {}
    for role,(folder,sha) in phases.items():
        item = owned_receipt(folder,'result.json',proofs)
        if not item:
            return
        sessions[role] = item
    lock_hash = sessions['reopened']['release']
    lock = next((f for f in audit.path.parent.glob('release-*.json') if digest(f)==lock_hash),None)
    if not lock:
        return
    proofs[str(lock)] = lock_hash
    bundle = read(lock)
    host = bundle.get('host', {})
    dll = Path(__file__).resolve().parents[1]/'tools/PlanDrawingReview.dll'
    if not dll.is_file() or digest(dll) != bundle.get('files',{}).get('tools/PlanDrawingReview.dll'):
        return
    module = digest(dll)
    errors, unclear = [], []
    resources = {k:host.get(k) for k in ('cad','tianzheng','template')}
    if not all(r and r.get('sha256') and r.get('path') for r in resources.values()):
        return
    for role,item in sessions.items():
        folder,sha = phases[role]
        result = read(folder/'result.json')
        item['resourcesMatch'] = all(result.get('resources',{}).get(k)==r for k,r in resources.items())
        item['module'] = result.get('moduleSHA256')
        if item['release'] != lock_hash:
            unclear.append(role)
        elif (item['source'] != sha or result.get('sourceSHA256') != sha or item['module'] != module
              or not item['resourcesMatch']
              or PureWindowsPath(item['executable'] or '') != PureWindowsPath(resources['cad']['path'])):
            errors.append(role)
        if not item['normal']:
            unclear.append(role)
    profile = ('r23.1' in resources['template']['path'].lower()
               and 'autocad 2020' in resources['cad']['path'].lower()
               and 'sys23x64' in resources['tianzheng']['path'].lower())
    active = Counter(r.get('type') for r in audit.model.values())
    native = {k:active[k] for k in ('TDbWall','TDbOpening','TDbAxisLabelSet','TDbDimension2')}
    machine = x64(dll)
    if (not profile or not machine or not native['TDbOpening'] or not native['TDbWall']
            or len({s['nonce'] for s in sessions.values()}) != len(phases)):
        unclear.append('运行环境')
    report(rows,emit,'T01','bound-review-hosts',
           dict(phases=sessions, resources=resources, reviewModuleAMD64=machine,
                registeredPathsMatch=profile, nativeVisible=native), sessions, errors, unclear,
           '核源图、重开及实打的宿主身份、锁定资源、复核模块架构和原生类型。版本路径仅作佐证，未验证插件全栈或无天正环境。')


def product(folder, record, name, proofs):
    expected = record.get('products',{}).get(name)
    path = folder/name
    if not expected or not path.is_file():
        return None
    if digest(path) != expected:
        raise ValueError('原生阶段产物指纹不符 '+str(path))
    proofs[str(path)] = expected
    return path


def list_readback(path):
    if not path:
        return None
    text = path.read_text(encoding='utf-8-sig')
    if not text.strip() or text.split()[0].upper() != '_.LIST':
        return None
    if len(re.findall(r'DXF名称\s*[:：]\s*TCH_OPENING\b', text, re.I)) != 1:
        return None
    return parse_list_opening(text)


def reading_matches(h, fields, obj):
    if not fields or obj.get('type') != 'TDbOpening' or fields['handle'] != h:
        return False
    sill = {'门':'openingDoorSill','窗':'openingWinSill'}.get(fields['kind'])
    if not sill:
        return None
    keys = (('widthMM','openingWidth'), ('heightMM','openingHeight'), ('sillMM',sill))
    if any(fields.get(k) is None or obj.get(j) is None for k,j in keys):
        return None
    return all(isclose(fields[k],obj[j],abs_tol=.01,rel_tol=0) for k,j in keys)


def command_record(text, target):
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if not lines:
        return None
    return dict(command=lines[0], singleSelection=len(re.findall(r'找到\s*1\s*个',text)) == 1,
                submitted=bool(re.search(r'(?:>|：|:)\s*'+re.escape(target)+r'$',lines[-1])),
                intact='\ufffd' not in text and '\x00' not in text)


def opening_checks(rows, audit, generated, writer, proofs, source, emit):
    stages = generated.get('stages') or []
    if not writer or not source or [x.get('mode') for x in stages[:2]] != ['write','captions']:
        return
    captions = writer.parent/'opening-numbers'
    records = []
    before_sha = generated.get('sourceSHA256')
    if before_sha != audit.guard.get('rootSourceSHA256'):
        return
    for folder,step in zip((writer,captions),stages):
        path = folder/'receipt.json'
        if not path.is_file():
            return
        rec = read(path)
        if (digest(path) != step['receiptSHA256'] or rec.get('sourceSHA256') != before_sha
                or rec.get('mode') != step['mode'] or rec.get('products',{}).get('candidate.dwg') != step['drawingSHA256']):
            raise ValueError('门窗写入与编号阶段回执不连续 '+str(folder))
        proofs[str(path)] = step['receiptSHA256']
        module = product(folder,rec,'module-readback.sha256',proofs)
        if not module:
            return
        if module.read_text(encoding='utf-8-sig').strip() != rec.get('workerSHA256'):
            raise ValueError('门窗写入模块与回执不一致 '+str(folder))
        before_sha = step['drawingSHA256']
        records.append(rec)
    plan = writer.parent/'prepared-plan.json'
    if not plan.is_file() or digest(plan) != records[0].get('resourceSHA256',{}).get('plan.json'):
        return
    if any(rec.get('workerSHA256') != generated.get('workerSHA256') for rec in records):
        raise ValueError('编号阶段写入模块与生成记录不符')
    proofs[str(plan)] = digest(plan)
    requests = [x for x in read(plan).get('captions',[]) if x.get('newNumber')]
    targets = {x['handle']:x['number'] for x in requests}
    if not targets or len(targets) != len(requests):
        return
    if any(not re.fullmatch('[0-9A-F]+',h) for h in targets):
        raise ValueError('编号对象句柄格式不正确')
    result_file = product(captions,records[1],'renumbered.json',proofs)
    if not result_file:
        return
    result = read(result_file)
    logs = {name[len('command-caption-'):-4] for name in records[1]['products']
            if name.startswith('command-caption-') and name.endswith('.txt')}
    linked = measurement(rows,'O09','opening-source-link')
    actual,commands = {},{}
    errors, missing = [],[]
    bad_codes, uncertain = [],[]
    for h,number in targets.items():
        files = [product(folder,record,'list-'+tag+'-'+h+'.txt',proofs)
                 for folder,record,tag in zip((writer,captions),records,('source','relabelled'))]
        old,new = map(list_readback, files)
        log = product(captions,records[1],'command-caption-'+h+'.txt',proofs)
        command = command_record(log.read_text(encoding='utf-8-sig'),number) if log else None
        obj = audit.model.get(h,{})
        first = reading_matches(h,old,source.get(h,{})) if old else None
        last = reading_matches(h,new,obj) if new else None
        link = linked.get(h,{})
        actual[h] = dict(sourceList=old, relabelledList=new, sourceMatch=first, finalMatch=last,
                         adopted=link.get('expected'), sourceBasis=link.get('basis'))
        if first is False or last is False:
            # Later approved repairs may change a property after the LIST command.
            if last is False and first is True and link.get('matches') and audit.sha != stages[1]['drawingSHA256']:
                missing.append(h)
            else:
                errors.append(h)
        elif first is None or last is None or not link.get('matches') or old['kind'] != new['kind']:
            missing.append(h)
        commands[h] = dict(target=number, log=command, written=result.get(h),
                           listed=new and new['code'], reopened=obj.get('openingLabel'),
                           visible=link.get('visible',[]))
        if not command or not new or not new.get('code') or not command['intact']:
            uncertain.append(h)
        elif (command['command'].casefold() != 'tchwinlab' or not command['singleSelection']
              or not command['submitted'] or new['handle'] != h or not link.get('linked')
              or obj.get('openingLabel') != number or number not in (link.get('visible') or [])):
            uncertain.append(h)
        if (h in result and result[h] != number) or (new and new['code'] and new['code'] != number):
            bad_codes.append(h)
    uncertain.extend(set(targets)^logs)
    uncertain.extend(set(targets)^set(result))
    report(rows,emit,'T02','public-opening-readback',actual,targets,errors,missing,
           '按句柄比较两次公开 LIST、原图与重开原生门窗的宽、高、离地及采用依据。仅验此业务路径，未证明所有 SDK 调用。')
    report(rows,emit,'T04','native-caption-commands',commands,set(targets)|logs|set(result),bad_codes,uncertain,
           '逐樘核冻结编号、TChWinLab 单选输入、写入结果、LIST 及重开自身号。未扩展授权，未验其他命令或面板。')


def check_runtime(rows, audit, generated, source, emit):
    writer,capture,proofs = audit.runtime_inputs
    host_checks(rows,audit,capture,proofs,emit)
    opening_checks(rows,audit,generated,writer,proofs,source,emit)
    check_diagnostics(rows,audit,emit)
