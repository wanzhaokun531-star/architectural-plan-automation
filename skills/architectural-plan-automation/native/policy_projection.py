"""Project the active Skill master to the dispatcher catalog and reference indexes."""
from pathlib import Path
import hashlib
import json
import re
import sys
from rule_execution_contract import load_rule_contract, sha


def project(skill,write=False):
    skill=Path(skill).resolve()
    policy=skill/'assets/plan-policy'
    master=policy/'all-plan-rules.json'
    data=json.loads(master.read_text('utf-8-sig'))
    catalog=policy/'rule-catalog.tsv'
    old=catalog.read_text('utf-8-sig').splitlines()
    lines=['PLANRULES1 '+sha(master.read_bytes())]
    titles=['# 平面规则索引','','本索引由 Skill [现行主汇编](../assets/plan-policy/all-plan-rules.json) 派生。模板数字应与主汇编一致，登记不代表规则验收通过。']
    prev=None
    for row in data['rules']:
        k=row['id']
        ex=row.get('execution',{})
        state=ex.get('state','paused' if row['section']=='12 散水与明沟规则保留但暂停' else 'active')
        text=sha(row['rule'].encode('utf-8'))
        action=ex.get('action','unclassified')
        if state!='active':
            action='none'
        elif ex.get('reviewedTextSHA256',text)!=text:
            action='changed'
        lines.append(' '.join(['RULE',k,state,action,text]))
        if row['section']!=prev:
            titles.extend(['','## '+row['section']])
            prev=row['section']
        titles.extend(['','**'+k+'**　'+row['rule']])
    lines.extend(l for l in old if l.startswith('PARAM '))
    lines.append('END')
    outputs={catalog:('\n'.join(lines)+'\n').encode('utf-8'),
             skill/'references/rule-index.md':('\n'.join(titles)+'\n').encode('utf-8')}
    docs=skill.parents[1]/'docs/规则汇编_20261105'
    if docs.is_dir():
        mirror=docs/'建筑施工图平面自动化通用规则_20261105.json'
        outputs[mirror]=master.read_bytes()
        outputs[mirror.with_suffix('.md')]=('\n'.join(titles).replace('../assets/plan-policy/','../../skills/architectural-plan-automation/assets/plan-policy/')+'\n').encode('utf-8')
    for f,body in outputs.items():
        if write:
            f.write_bytes(body)
        if f.read_bytes()!=body:
            raise ValueError('规则投影与当前正文不一致 '+str(f))
    return load_rule_contract(skill)


if __name__=='__main__':
    print(project(Path(__file__).resolve().parents[1],write=sys.argv[1:]==['--write'])['masterSHA256'])
