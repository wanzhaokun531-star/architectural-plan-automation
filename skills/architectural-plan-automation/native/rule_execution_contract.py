"""Check the projection from the current master rule text to the native execution catalog."""
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path


RULE_TOKEN = r'[A-Z]{1,3}\d{2}'
REFERENCE = re.compile(rf'(?<![A-Za-z0-9])({RULE_TOKEN})(?![A-Za-z0-9])')
RANGE = re.compile(rf'(?<![A-Za-z0-9])([A-Z]{{1,3}})(\d{{2}})\s*(?:至|到|[-~～–—])\s*([A-Z]{{1,3}})?(\d{{2}})(?![A-Za-z0-9])')


def referenced_rule_ids(text, known_ids):
    """Return known direct references, expanding inclusive ranges within the same family."""
    referenced = {key for key in REFERENCE.findall(text) if key in known_ids}
    for family, first, end_family, last in RANGE.findall(text):
        if end_family and family != end_family:
            continue
        start, end = int(first), int(last)
        if start <= end and family + first in known_ids and family + last in known_ids:
            referenced.update(key for n in range(start, end + 1) if (key := f'{family}{n:02d}') in known_ids)
    return referenced


def sha(data):
    return hashlib.sha256(data).hexdigest().upper()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_rule_contract(master_bytes, catalog_bytes):
    master = json.loads(master_bytes.decode('utf-8-sig'))
    rows = master.get('rules')
    require(isinstance(rows, list) and bool(rows) and master.get('ruleCount') == len(rows), 'Master rule count differs')
    declared = {}
    replacements = {}
    for row in rows:
        require(isinstance(row,dict) and isinstance(row.get('execution',{}),dict), 'Invalid master rule metadata')
        key = row.get('id')
        require(isinstance(key, str) and re.fullmatch(r'[A-Z]+[0-9]+', key) and key not in declared,
                'Invalid or repeated master rule ID: ' + str(key))
        require(isinstance(row.get('rule'), str) and row['rule'].strip(), 'Missing master rule text: ' + key)
        declared[key] = row
        for old in row.get('execution', {}).get('replaces', []):
            require(old != key and old not in replacements, 'Ambiguous replacement: ' + str(old))
            replacements[old] = key
    require(all(old in declared and new not in replacements for old,new in replacements.items()), 'Ambiguous replacement chain')
    if 'sections' in master:
        section_rules = [block['args'] for section in master['sections'] for block in section['blocks'] if block['kind']=='rule']
        require(len(section_rules)==len(rows) and dict(section_rules)=={k:r['rule'] for k,r in declared.items()},
                'Master section text or rule coverage differs')
    source_hash = sha(master_bytes)
    lines = [line.split() for line in catalog_bytes.decode('utf-8-sig').splitlines() if line.strip()]
    require(len(lines)>=3 and lines[0]==['PLANRULES1', source_hash] and lines[-1]==['END'], 'Native catalog header or end differs')
    native = {}
    params = {}
    for parts in lines[1:-1]:
        if len(parts)==5 and parts[0]=='RULE':
            _,key,state,action,revision = parts
            require(key not in native, 'Duplicate native rule: ' + key)
            native[key] = (state,action,revision)
        elif len(parts)==4 and parts[0]=='PARAM':
            _,key,name,value = parts
            pair = (key,name)
            require(pair not in params and pair in {('B04','storey-height-mm'),('D23','stair-extension')}, 'Invalid native parameter: ' + repr(pair))
            try:
                number = Decimal(value)
            except InvalidOperation as error:
                raise ValueError('Invalid native parameter number: ' + key) from error
            require(number.is_finite() and number>0,'Invalid native parameter number: ' + key)
            params[pair] = number
        else:
            raise ValueError('Unknown native rule-catalog line: ' + ' '.join(parts)[:120])
    require(native.keys()==declared.keys(), 'Master/native rule IDs differ: ' + ', '.join(sorted(native.keys() ^ declared.keys())))
    require(list(native)==list(declared), 'Native rule order differs from master compilation')
    result = {}
    for key,row in declared.items():
        meta = row.get('execution', {})
        revision = sha(row['rule'].encode('utf-8'))
        state = 'retired' if key in replacements else meta.get('state', 'paused' if row.get('section')=='12 散水与明沟规则保留但暂停' else 'active')
        action = meta.get('action', 'unclassified')
        require(isinstance(action,str) and re.fullmatch(r'[a-z][a-z0-9-]*',action),'Invalid declared native action: ' + key)
        digest = meta.get('reviewedTextSHA256')
        effective = 'none' if state!='active' else 'changed' if digest is not None and digest!=revision else action
        require(state in {'active','paused','retired'} and native[key]==(state,effective,revision), 'Master/native rule text, state or action differs: ' + key)
        if 'skillAudit' in meta:
            require(state=='active' and revision==meta.get('skillTextSHA256'), '执行映射未随正文复核 '+key)
        result[key] = dict(state=state,declaredAction=action,action=effective,textSHA256=revision,
                           skillAudit=meta.get('skillAudit'),skillTextSHA256=meta.get('skillTextSHA256'),
                           reviewedTextSHA256=digest, references=sorted(referenced_rule_ids(row['rule'],declared)))
    # Validate parameters for the actions that read them. Other modes need no extra project inputs.
    if 'B04' in result and result['B04']['action']=='floor-datum-readback':
        parsed = re.findall(r'默认层高\s+(\d+(?:\.\d+)?)\s*m', declared['B04']['rule'])
        require(len(parsed)==1 and params.get(('B04','storey-height-mm'))==Decimal(parsed[0])*1000,
                'B04 default storey height differs between master and native parameter')
        configured = (master.get('wallHeightFinalizationPolicy') or {}).get('missingSourceDefaultMM')
        if configured is not None:
            require(params['B04','storey-height-mm']==Decimal(str(configured)), 'B04 default differs from wall-height policy')
    else:
        require(('B04','storey-height-mm') not in params,'Unused B04 storey height parameter')
    stair = params.get(('D23','stair-extension'))
    uses_stair = result.get('D23',{}).get('action')=='stair-extension'
    require(uses_stair==(stair is not None) and (stair is None or stair<100),'D23 stair parameter or action differs')
    return {'masterSHA256':source_hash,'catalogSHA256':sha(catalog_bytes),'rules':result,
            'parameters':{k+'.'+n:float(v) for (k,n),v in params.items()}}


def load_rule_contract(skill):
    directory = Path(skill)/'assets/plan-policy'
    return read_rule_contract((directory/'all-plan-rules.json').read_bytes(),(directory/'rule-catalog.tsv').read_bytes())
