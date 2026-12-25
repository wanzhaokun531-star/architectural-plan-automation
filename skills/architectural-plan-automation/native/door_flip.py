"""Verify a pair against the original DWG, audited print and pre-repair model."""
import json
import math
import re
from pathlib import Path

from caption_clearance import face_offset
from plan_runtime_identity import digest, read


def _pinned(file, sha):
    if not isinstance(sha, str) or digest(file) != sha.upper():
        raise ValueError("换侧依据与已记录指纹不符")
    return read(file)


def _standard(row, record, walls):
    """The original ink box must be at the arc-opposite standard position."""
    if row.get('type') != 'TDbOpening' or row.get('visibleForPlot') is False:
        raise ValueError('非可见普通门')
    a, b = row['grips'][1:3]
    p, q = record['endpoints']
    if not any(max(math.dist(a[:2], x[:2]), math.dist(b[:2], y[:2])) <= .02
               for x, y in ((p, q), (q, p))):
        raise ValueError('门洞位置发生变化')
    mid = [(a[k]+b[k])/2 for k in (0, 1)]
    axis = int(abs(a[0]-b[0]) < abs(a[1]-b[1]))
    cross = 1-axis
    arcs = [t['middle'][cross]-mid[cross] for t in row['parts'] if t['kind']=='arc']
    if not arcs or not min(arcs)*max(arcs) > 0:
        raise ValueError('无唯一开启侧')
    side = -1 if arcs[0] > 0 else 1
    text, = [t for t in row['parts'] if t['kind']=='text']
    if not record.get('number') or text['value'] != record['number']:
        raise ValueError('原门号不一致')
    lo, hi = text['bounds']
    half = [(hi[i]-lo[i])/2 for i in (0, 1)]
    mid[cross] += side*(face_offset(row, walls, mid, axis, side)+120+half[cross])
    if not all(half[i]>0 and abs((lo[i]+hi[i])/2-mid[i])<=.02 for i in (0, 1)):
        raise ValueError('缺少原标准位置的门号碰撞')
    return side, (lo, hi)


def overlap(a, b):
    return all(min(a[1][i], b[1][i])-max(a[0][i], b[0][i]) > .02 for i in (0, 1))


def _verified_peer(entry, basis):
    proof, ref = entry['collision'], entry['collisionReview']
    view, side = entry['view'], entry['side']
    h = entry['handle'].upper()
    sha = entry['sourceDrawingSHA256'].upper()
    if (entry['kind']!='door' or entry.get('approvedAlong') or type(side) is not int or side not in (-1,1)
            or not isinstance(entry['reason'],str) or not entry['reason'].strip()
            or proof['check']!='construction-depth-print' or type(view) is not int
            or not 1<=view<=len(basis['layouts']) or basis['layouts'][view-1]!=proof['view']
            or not re.fullmatch('[A-F0-9]{64}',sha) or sha=='0'*64):
        return None
    handles = [s.strip().upper() for s in proof['object'].split(',')]
    if len(handles)!=2 or handles.count(h)!=1:
        return None
    other, = [s for s in handles if s!=h]
    peer, = [r for r in basis['captions'] if r['handle'].upper()==other]
    if peer['kind']!='door' or peer['view']!=view or peer.get('approvedAlong'):
        return None
    review_file = Path(ref['path'])
    if (not review_file.is_absolute() or str(review_file).startswith(('\\\\','//'))
            or review_file.name!='review.json'):
        return None
    review = _pinned(review_file, ref['sha256'])
    audit = review_file.parent
    pins = review['evidenceDigests']
    drawing = Path(ref.get('drawing') or review['inputDrawing'])
    if (not drawing.is_absolute() or str(drawing).startswith(('\\\\','//'))
            or drawing.suffix.lower()!='.dwg' or digest(drawing)!=sha
            or review['drawingSHA256'].upper()!=sha or review['sourceSHA256'].upper()!=basis['sourceSHA256'].upper()):
        return None
    paper = _pinned(audit/'construction-depth-print.json', pins['construction-depth-print.json'])
    plots = _pinned(audit/'plots/result.json', pins['plots/result.json'])
    layout = proof['view']
    if (paper['drawingSHA256'].upper()!=sha or plots['sourceSHA256'].upper()!=sha
            or paper['checkedLayouts']!=plots['layouts'] or plots['layouts'].count(layout)!=1):
        return None
    pdf = 'sheet-%d.pdf' % (plots['layouts'].index(layout)+1)
    if digest(audit/'plots'/pdf)!=plots['products'][pdf].upper():
        return None
    labels = {h:entry['number'],other:peer['number']}
    def matches(item):
        ids = [v.upper() for v in item.get('objects',[])]
        return (item.get('layout')==layout and item.get('pair')==['opening','opening']
                and len(ids)==2 and set(ids)==set(labels) and item.get('values')==[labels[k] for k in ids])
    if not any(matches(i) for i in paper['collisions']):
        return None
    model = audit/'plots/model.jsonl'
    if digest(model)!=plots['products'][model.name].upper():
        return None
    walls, pair = [], {}
    with model.open(encoding='utf-8-sig') as rows:
        for obj in map(json.loads, rows):
            key = obj['handle'].upper()
            if obj.get('type')=='TDbWall':
                walls.append(obj)
            if key in labels:
                if key in pair:
                    return None
                pair[key] = obj
    old_side, first = _standard(pair[h],entry,walls)
    _, second = _standard(pair[other],peer,walls)
    return other if old_side==-side and overlap(first,second) else None


def verified_peer(entry, basis):
    if not entry.get('collisionReview'):
        return None
    try:
        return _verified_peer(entry,basis)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
        return None


def writer_captions(rows, basis):
    """Only issue the native side override from an independently checked basis."""
    prepared = []
    for raw in rows:
        row = dict(raw)
        row.pop('verifiedFlipSide', None)
        row.pop('flipBasis', None)
        prepared.append(row)
        candidates = [r for r in basis.get('captions', ()) if r['handle'].upper()==row['handle'].upper()]
        if not (row.get('collisionReview') or (row.get('collision') or {}).get('check')=='construction-depth-print'
                or any(r.get('collisionReview') for r in candidates)):
            continue
        if len(candidates)!=1:
            raise ValueError('缺少唯一门号依据 '+row['handle'])
        expected = candidates[0]
        peer = verified_peer(expected, basis)
        if (not peer or any(row[k]!=expected.get(k) for k in
                ('number','side','view','kind','collision','collisionReview','sourceDrawingSHA256',
                 'reason','approvedAlong','endpoints') if k in row)):
            raise ValueError('门号换侧缺少与本单一致的实打碰撞依据 '+row['handle'])
        peer_record, = [c for c in basis['captions'] if c['handle'].upper()==peer]
        row.update(kind='door', side=expected['side'], verifiedFlipSide=expected['side'],
                   flipBasis=dict(sourceSHA256=basis['sourceSHA256'],layouts=basis['layouts'],
                                  captions=[expected,peer_record]))
    return prepared


def check_staged_captions(job):
    # A direct CLI call or a split renumbering batch may omit the peer from
    # its top-level list. Never accept a caller-supplied side flag by itself.
    for row in job.get('captions') or []:
        if not row.get('verifiedFlipSide'):
            continue
        bound = writer_captions([row], row.get('flipBasis') or {})[0]
        if not bound.get('verifiedFlipSide') or bound != row:
            raise ValueError('原生门号换侧与实打依据不一致')
