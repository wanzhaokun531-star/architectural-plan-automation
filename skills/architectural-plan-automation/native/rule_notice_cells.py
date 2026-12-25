"""Reconcile frozen notice text only. Do not infer a design value from a placeholder."""
from pathlib import Path
from plan_runtime_identity import read
from plan_depth_strip_and_titleblock import _strip_text_leaves, validate_bottom_strip_replacements

WORDS=('待核','待确认','待调整')


def restore_notices(depth,prepared):
    """Only restore an omitted, explicit notice on one unambiguous sheet before writing."""
    sheets=(depth.get('titleAndArea') or {}).get('sheets') or []
    targets=prepared.get('depthPaperSheets') or []
    operations=[]
    for sheet in sheets:
        layout=sheet.get('layout')
        if not layout or sum(s.get('layout')==layout for s in sheets)!=1:
            continue
        hits=[s for s in targets if s.get('layout')==layout]
        if len(hits)!=1 or not sheet.get('drawingTitle') or hits[0].get('drawingTitle')!=sheet['drawingTitle']:
            continue
        actual=hits[0]
        for kind in ('bottomStripReplacements','titleblockAttributes'):
            declared=sheet.get(kind) or {}
            values=actual.get(kind)
            if not isinstance(values,dict):
                continue
            for key,word in declared.items():
                if word not in WORDS or key in values or not key:
                    continue
                if kind=='bottomStripReplacements':
                    if (not actual.get('bottomStripDonor') or not key.startswith('H-')
                            or list(declared.values()).count(word)!=1
                            or validate_bottom_strip_replacements({key:word})):
                        continue
                elif (not actual.get('titleblockDwg') or key!='项目编号'
                      or sheet.get('projectCode') or sheet.get('pendingProjectCodeCell')
                      or (depth.get('projectIdentity') or {}).get('projectCode')
                      or ((depth.get('titleAndArea') or {}).get('projectIdentity') or {}).get('projectCode')
                      or '工程编号' in values):
                    continue
                actual[kind]=values=dict(values)
                values[key]=word
                operations.append(dict(layout=layout,kind=kind,key=key,word=word))
    return operations


def level_cells(strip):
    """Match the row and column using the actual table separators in each space."""
    leaves=_strip_text_leaves(strip)
    segments=strip.get('tableLines') or [p for p in strip.get('parts',[]) if p.get('kind')=='line']
    def header(text):
        hits=[t for t in leaves if t['value']==text]
        return hits[0] if len(hits)==1 else None
    column,name=header('结构标高'),header('房间名称')
    if not column or not name:
        return None
    x=(column['x0']+column['x1'])/2
    left=(name['x0']+name['x1'])/2
    if left>=x:
        return None
    lines=[]
    for line in segments:
        if not line.get('visibleForPlot',True) or not line.get('a') or not line.get('b'):
            continue
        a,b=line['a'],line['b']
        if abs(a[1]-b[1])<.01 and min(a[0],b[0])<left<x<max(a[0],b[0]):
            lines.append((a[1],min(a[0],b[0]),max(a[0],b[0])))
    levels=sorted(set(y for y,_,_ in lines))
    for low,high in zip(levels,levels[1:]):
        if low<name['cy']<high and low<column['cy']<high:
            break
    else:
        return None
    splits=[t['a'][0] for t in segments if t.get('a') and t.get('b')
            and t.get('visibleForPlot',True) and abs(t['a'][0]-t['b'][0])<.01
            and left<t['a'][0]<x and min(t['a'][1],t['b'][1])<=low+.01 and max(t['a'][1],t['b'][1])>=high-.01]
    if len(set(splits))!=1:
        return None
    divider=splits[0]
    rows={}
    for y0,y1 in reversed(list(zip(levels,levels[1:]))):
        if y1>low:
            continue
        if not any(t.get('visibleForPlot',True) and t.get('a') and t.get('b')
                   and abs(t['a'][0]-divider)<.01 and abs(t['b'][0]-divider)<.01
                   and min(t['a'][1],t['b'][1])<=y0+.01 and max(t['a'][1],t['b'][1])>=y1-.01 for t in segments):
            break
        lo=max(l for y,l,_ in lines if y in (y0,y1))
        hi=min(r for y,_,r in lines if y in (y0,y1))
        row=[t for t in leaves if y0<t['cy']<y1 and lo<=t['x0'] and t['x1']<=hi]
        labels=[t['value'] for t in row if t['x1']<=divider]
        values=[t['value'] for t in row if t['x0']>=divider]
        if len(labels)!=1 or labels[0] in rows:
            return None
        rows[labels[0]]=values
    return rows or None


def template_roles(template_sha,old):
    config=read(Path(__file__).resolve().parents[1]/'assets/annotation-template/construction-depth-template.json')
    if not template_sha or config['referenceTemplate']['sha256']!=template_sha:
        return []
    return [r['room'].split('、') for r in config['elevationTableDefaults']['rows'] if r['offset']==old]


def compare_cells(model,paper,word,mirror,roles=None):
    def collect(items):
        return level_cells(items[0]) if len(items)==1 else None
    m,p=collect(model),collect(paper)
    observed=sorted(k for k,v in (p or {}).items() if v==[word])
    state='unbound'
    if p and (not mirror or m):
        if (mirror and m!=p) or not observed or any(len(v)!=1 for v in p.values()):
            state='mismatch'
        else:
            state='matched'
    intended=[]
    if state=='matched':
        if not roles or len(roles)!=1:
            state='unbound'
        else:
            intended=sorted(k for k in p if set(k.split('、'))<=set(roles[0]))
            if not intended:
                state='unbound'
            elif intended!=observed:
                state='mismatch'
    return dict(model=m,paper=p,rows=observed,expectedRows=intended,state=state)


def repair_results(audit,rows,sheets,errors,pending):
    inp=getattr(audit,'label_inputs',{}) or {}
    for op in inp.get('noticeRepairs',[]):
        layout,key,word=op['layout'],op['key'],op['word']
        item=sheets.get(layout,{})
        token=layout+'/'+key
        if op['kind']=='bottomStripReplacements':
            cell=item.get('strip',{}).get(key,{})
            result=cell.get('cells',{}).get('state')
            ok=None if result=='unbound' else cell.get('expected')==word and result=='matched'
        else:
            cell=item.get('fields',{}).get(key,{})
            ok=cell.get('value')==word and item.get('requested',{}).get(key)==word
        if ok is None:
            pending.append(token)
        elif not ok:
            errors.append(token)
        elif not (audit.pdf and audit.ink.get('verified') and layout in audit.ink.get('checkedLayouts',[])):
            pending.append(token)
            ok=None
        rows['Q08']['repairs'].append(dict(origin='automatic-before-write',strategy='restore-notice',
            attempt=1,objects=[token],before='omitted',after=word,operation=op,
            receipt=inp.get('noticePlanSHA256'),objectRecheck=cell,rechecked=ok,finalDrawingSHA256=audit.sha))
    if inp.get('noticeRepairs'):
        outcomes=[s['rechecked'] for s in rows['Q08']['repairs'] if s.get('strategy')=='restore-notice']
        rows['Q08']['repairState']='automatic-rechecked' if all(outcomes) else 'automatic-unresolved'
