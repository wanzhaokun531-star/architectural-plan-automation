"""Solve a stair from adopted finished levels and usable runs. Units are millimetres."""
import argparse
import hashlib
import json
import math
import re
import shlex
from fractions import Fraction
from pathlib import Path

# Public commands from the Tianzheng floor-plan menu. Only verified DXF names are accepted.
COMMANDS = {
    '双跑楼梯': 'TRStair', '多跑楼梯': 'TMultiStair', '直线梯段': 'TLStair',
    '圆弧梯段': 'TAStair', '任意梯段': 'TCStair', '双分平行': 'TDrawParallelStair',
    '双分转角': 'TDrawCornerStair', '双分三跑': 'TDrawDoubleMulStair',
    '剪刀楼梯': 'TDrawScissorsStair', '交叉楼梯': 'TDrawCrossStair',
    '三角楼梯': 'TDrawTriangleStair',
}
FAMILY = {'双跑楼梯': 'TCH_RECTSTAIR'}
INPUT = 'plan.stair-design-input.v1'
READBACK = 'plan.stair-design-readback.v1'


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest().upper()


def load(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def number(value):
    require(type(value) in (str, int, float), '尺寸须为有限数值')
    return Fraction(str(value))


def fields(row, names):
    allowed = set(names.split())
    require(isinstance(row, dict) and set(row) == allowed,
            '输入字段不符，应为 ' + ', '.join(sorted(allowed)))


def text_value(value):
    require(isinstance(value, str) and bool(value.strip()), '缺少来源、楼层或业务标识')
    return value


def solve_arc(row, limits):
    fields(row, 'id floor type heightBasis geometryBasis fromLevelMM toLevelMM innerRadiusMM outerRadiusMM railCentreRadiusMM checkOffsetMM sweepDeg originMM rotationDeg hand expression landingMM')
    for name in ('id', 'floor', 'heightBasis', 'geometryBasis'):
        text_value(row[name])
    require(row['hand'] in ('左', '右') and row['expression'] in ('首层', '中间层', '顶层'), '缺少弧梯转向或楼层表达')
    require(isinstance(row['originMM'], list) and len(row['originMM']) == 2, '缺少弧梯圆心')
    inner, outer, rail, offset, sweep = (number(row[k]) for k in
        ('innerRadiusMM', 'outerRadiusMM', 'railCentreRadiusMM', 'checkOffsetMM', 'sweepDeg'))
    require(0 < inner < outer and rail > 0 and offset > 0 and inner < rail + offset <= outer
            and 0 < sweep <= 360, '弧梯半径、量距或圆心角无效')
    lower, upper = (number(row[k]) for k in ('fromLevelMM','toLevelMM'))
    rise = upper - lower
    require(rise > 0 and outer - inner >= number(limits['minWidthMM']) > 0
            and number(row['landingMM']) >= number(limits['minLandingMM']) > 0, '弧梯高差、宽度或平台不满足采用条件')
    low, target, high = (number(limits[k]) for k in ('minRiserMM', 'targetRiserMM', 'maxRiserMM'))
    narrow, preferred, wide = (number(limits[k]) for k in ('minGoingMM', 'targetGoingMM', 'maxGoingMM'))
    first, last = limits['minRisersPerFlight'], limits['maxRisersPerFlight']
    require(0 < low <= target <= high and 0 < narrow <= preferred <= wide
            and type(first) is int and type(last) is int and 2 <= first <= last <= 200, '弧梯项目设计限值无效')
    choices = []
    for count in range(first, last + 1):
        angle = float(sweep / (count - 1))
        chord = 2 * float(rail + offset) * math.sin(math.radians(angle) / 2)
        if angle <= 180 and low <= rise / count <= high and float(narrow) <= chord <= float(wide):
            score = float(abs(rise / count - target) / target) + abs(chord - float(preferred)) / float(preferred)
            choices.append((score, count, chord, angle))
    require(choices, '弧梯高差和实测内侧踏宽没有共同可行的等分方案')
    _, count, chord, angle = min(choices)
    return dict(id=row['id'], floor=row['floor'], type=row['type'], command=COMMANDS[row['type']],
                fromLevelMM=float(lower), toLevelMM=float(upper), riseMM=float(rise), totalRisers=count,
                flightRisers=[count], riserMM=float(rise/count), goingMM=chord, goings=count-1,
                sectorDeg=angle, sweepDeg=float(sweep), innerRadiusMM=float(inner), outerRadiusMM=float(outer),
                railCentreRadiusMM=float(rail), checkOffsetMM=float(offset), widthMM=float(outer-inner),
                landingMM=float(number(row['landingMM'])), originMM=[float(number(x)) for x in row['originMM']],
                rotationDeg=float(number(row['rotationDeg'])), hand=row['hand'], expression=row['expression'])


def solve(row, limits):
    if row.get('type') == '圆弧梯段':
        return solve_arc(row, limits)
    fields(row, 'id floor fromLevelMM toLevelMM heightBasis geometryBasis type runsMM widthMM landingMM wellGapMM clearWellWidthMM originMM rotationDeg hand expression')
    for key in ('id', 'floor', 'heightBasis', 'geometryBasis'):
        text_value(row[key])
    shape = row['type']
    require(shape in COMMANDS, '未登记的天正楼梯菜单项')
    # Branching routes require separate vertical paths, not the sum of every branch.
    require(shape in ('双跑楼梯', '多跑楼梯', '直线梯段'), '该型需要专项通行路径解算：' + shape)
    origin = row['originMM']
    require(isinstance(origin, list) and len(origin) == 2, '缺少定位点')
    origin = [float(number(x)) for x in origin]
    rotation = float(number(row['rotationDeg']))
    require(row['hand'] in ('左', '右') and row['expression'] in ('首层', '中间层', '顶层'), '缺少转向或楼层表达')
    rise = number(row['toLevelMM']) - number(row['fromLevelMM'])
    runs = [number(v) for v in row['runsMM']]
    count = len(runs)
    require(0 < count <= 24 and all(x > 0 for x in runs), '缺少已扣平台的有效进深或行走线长度')
    if shape == '双跑楼梯':
        require(count == 2, '双跑楼梯须给两个有效进深')
    elif shape == '直线梯段':
        require(count == 1, '单梯段须给其自身两端完成面及行走线长度')
    else:
        require(count >= 2, '多跑楼梯缺少梯段')
    require(rise > 0, '上下端完成面高差须为正')
    width, landing = number(row['widthMM']), number(row['landingMM'])
    require(width > 0 and landing > 0, '梯段、平台净尺寸须为正')
    gap, clear_width = number(row['wellGapMM']), number(row['clearWellWidthMM'])
    require(gap >= 0 and clear_width >= width, '楼梯间净宽或梯井宽度无效')
    if shape == '双跑楼梯':
        require(2 * width + gap <= clear_width, '双跑梯的两跑净宽与梯井放不进梯间')
    hmin, htarget, hmax, bmin, btarget, bmax = (number(limits[k]) for k in
        ('minRiserMM', 'targetRiserMM', 'maxRiserMM', 'minGoingMM', 'targetGoingMM', 'maxGoingMM'))
    require(0 < hmin <= htarget <= hmax and 0 < bmin <= btarget <= bmax, '项目梯级范围或目标值无效')
    lo, hi = limits['minRisersPerFlight'], limits['maxRisersPerFlight']
    require(type(lo) is int and type(hi) is int and 2 <= lo <= hi <= 200, '每跑踢面级数上下限无效')
    require(width >= number(limits['minWidthMM']) > 0 and landing >= number(limits['minLandingMM']) > 0,
            '梯宽或平台净深不满足采用条件')
    # With a landing at the upper end, n risers occupy n-1 horizontal intervals.
    # Candidate common goings are either the target or a limiting measured run.
    pitches = {btarget}
    for run in runs:
        pitches.update(run / (n - 1) for n in range(lo, hi + 1) if bmin <= run / (n - 1) <= btarget)
    best = None
    for pitch in sorted(pitches, reverse=True):
        capacities = [min(hi, int(run // pitch) + 1) for run in runs]
        if min(capacities) < lo:
            continue
        for total in range(max(lo * count, math.ceil(rise / hmax)),
                           min(sum(capacities), math.floor(rise / hmin)) + 1):
            height = rise / total
            score = (abs(height - htarget) / htarget + abs(pitch - btarget) / btarget,
                     abs(height - htarget), -pitch, total)
            if best is None or score < best[0]:
                best = (score, pitch, total, capacities)
    require(best is not None, '层高、平台与有效进深无可行组合，请核对该梯间条件')
    _, pitch, total, capacities = best
    levels = [lo] * count
    for _ in range(total - sum(levels)):
        i = min((i for i in range(count) if levels[i] < capacities[i]), key=lambda i: (levels[i], i))
        levels[i] += 1
    return dict(id=row['id'], floor=row['floor'], type=shape, command=COMMANDS[shape],
                fromLevelMM=float(number(row['fromLevelMM'])), toLevelMM=float(number(row['toLevelMM'])),
                riseMM=float(rise), totalRisers=total, riserMM=float(rise / total),
                goingMM=float(pitch), flightRisers=levels,
                usedRunMM=[float((n - 1) * pitch) for n in levels],
                widthMM=float(width), landingMM=float(landing), wellGapMM=float(gap), originMM=origin, rotationDeg=rotation,
                hand=row['hand'], expression=row['expression'])


def prepare(source, specification):
    return prepare_bound(digest(source), specification)


def prepare_bound(source_hash, specification):
    doc = load(specification)
    fields(doc, 'contract sourceSHA256 profiles stairs')
    require(doc['contract'] == INPUT and source_hash == doc['sourceSHA256'], '原图指纹或计算合同不符')
    rows = []
    for stair in doc['stairs']:
        expected='profile geometry inventoryKeys' if 'inventoryKeys' in stair else 'profile geometry'
        fields(stair,expected+(' clearanceReview' if 'clearanceReview' in stair else ''))
        if 'inventoryKeys' in stair:
            require(isinstance(stair['inventoryKeys'],list) and
                    all(isinstance(x,str) and x.strip() for x in stair['inventoryKeys']), '清点关联标识无效')
        limits = doc['profiles'][stair['profile']]
        fields(limits, 'basis minRiserMM targetRiserMM maxRiserMM minGoingMM targetGoingMM maxGoingMM minRisersPerFlight maxRisersPerFlight minWidthMM minLandingMM')
        text_value(limits['basis'])
        solved=solve(stair['geometry'],limits)
        if 'clearanceReview' in stair:
            from stair_clearance import compare
            cfg=stair['clearanceReview']
            require(cfg.get('confirmedHand')==solved['hand'] and cfg.get('decisionBasis'),'起步方向缺确认或与楼梯计算矛盾')
            report=compare(dict(cfg,fromLevelMM=solved['fromLevelMM'],riserMM=solved['riserMM']),cfg.get('sourceObjects',[]))
            require(not any(x['status']=='conflict' for x in report['options'][solved['hand']]['hits']),'楼梯已证实净距冲突')
            solved['sideComparison']=report
        rows.append(solved)
    require(rows and len({r['id'] for r in rows}) == len(rows), '缺少楼梯或楼梯实例标识重复')
    return dict(contract='plan.stair-design.v1', sourceSHA256=doc['sourceSHA256'],
                designSHA256=digest(specification), stairs=rows)


def double_list_properties(reference, handle):
    path = Path(reference['path'])
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest().upper() == reference['sha256'], '天正 LIST 原始读回已变更')
    try:
        lines = raw.decode('utf-8-sig').splitlines()
    except UnicodeDecodeError:
        lines = raw.decode('gb18030').splitlines()
    blocks, current = [], {}
    for line in lines:
        match = re.fullmatch(r'\s*([^:：]+?)\s*[:：]\s*(.*?)\s*', line)
        if match:
            key, value = match.groups()
            if key == 'DXF名称':
                current = {}
                blocks.append(current)
            if key in ('DXF名称','对象句柄','对象类型','一跑步数','二跑步数','踏步高','踏步宽','楼梯高','梯段宽','梯间宽','平台宽','底标高','楼层标记','上楼位置'):
                current[key] = value
    found = [r for r in blocks if r.get('对象句柄', '').upper() == handle]
    require(found and all(r == found[0] for r in found), '天正 LIST 找不到唯一一致的楼梯句柄：' + handle)
    return found[0]


def check_double_list(actual):
    row = double_list_properties(actual['listEvidence'], actual['handle'])
    require(row['DXF名称'] == actual['dxfName'] and row['对象类型'] == '双跑楼梯'
            and row['楼层标记'] == actual['expression'] and row['上楼位置'] == actual['hand']+'边', '原生楼梯类型、首跑所在侧或楼层表达不符')
    require([int(row[k]) for k in ('一跑步数','二跑步数')] == actual['flightRisers'], 'LIST 两跑实际级数不符')
    for native, key in [('踏步高','riserMM'),('踏步宽','goingMM'),('楼梯高','riseMM'),('平台宽','landingMM'),
                        ('梯段宽','widthMM'),('底标高','fromLevelMM')]:
        tolerance = Fraction('0.011')
        if native == '踏步高':
            # LIST may render only integer millimetres; independent floor rise,
            # native riser counts and the unrounded business value are checked separately.
            places = len(row[native].partition('.')[2])
            tolerance = Fraction(1, 2 * 10**places)
        require(abs(number(row[native]) - number(actual[key])) <= tolerance, 'LIST 实际字段不符：' + native)
    require(abs(number(row['梯间宽']) - 2*number(actual['widthMM']) - number(actual['wellGapMM'])) <= Fraction('0.1'),
            'LIST 梯间净宽与梯井、两跑宽度不符')


def collect(plan, drawing, review):
    require(review.get('contract') == 'plan.stair-reopen-review.v1' and review.get('savedReopened') is True
            and review.get('outputSHA256') == digest(drawing), '读回采集须绑定独立重开的最终 DWG')
    rows = []
    for item in review['stairs']:
        fields(item, 'id floor command handle listEvidence originMM rotationDeg nativeEditVerified eachFlightEditable routeAndLandingVerified cutVerified oldGraphicsAbsent')
        native = double_list_properties(item['listEvidence'], item['handle'])
        require(native['DXF名称'] == 'TCH_RECTSTAIR', '暂未登记该类型的 LIST 字段')
        counts = [int(native[k]) for k in ('一跑步数','二跑步数')]
        require(min(counts) > 0, '天正读回级数无效')
        h, bottom = number(native['楼梯高']), number(native['底标高'])
        w = number(native['梯段宽'])
        pos = native['上楼位置']
        require(pos in ('左边','右边'), '天正上楼位置不可读')
        rows.append(dict(item, flightRisers=counts, totalRisers=sum(counts), dxfName=native['DXF名称'],
                         fromLevelMM=float(bottom), toLevelMM=float(bottom + h), riseMM=float(h),
                         riserMM=float(h/sum(counts)), goingMM=float(number(native['踏步宽'])),
                         widthMM=float(w), wellGapMM=float(number(native['梯间宽']) - 2*w),
                         landingMM=float(number(native['平台宽'])), hand=pos[0], expression=native['楼层标记']))
    facts = dict(contract=READBACK, sourceSHA256=plan['sourceSHA256'], designSHA256=plan['designSHA256'],
                 savedReopened=True, outputSHA256=review['outputSHA256'], stairs=rows)
    verify(plan, drawing, facts)
    return facts


def verify(plan, drawing, facts):
    require(facts['contract'] == READBACK and facts['savedReopened'] is True
            and facts['outputSHA256'] == digest(drawing)
            and facts['sourceSHA256'] == plan['sourceSHA256']
            and facts['designSHA256'] == plan['designSHA256'], '重开凭据与本版图纸或计算输入不符')
    rows = facts['stairs']
    ids = [r['id'] for r in rows]
    require(len(ids) == len(set(ids)) and set(ids) == {r['id'] for r in plan['stairs']}, '重开楼梯漏项或重复')
    handles = set()
    for design in plan['stairs']:
        actual = next(r for r in rows if r['id'] == design['id'])
        label = design['floor'] + '/' + design['id'] + '：'
        expected_type = FAMILY.get(design['type'])
        require(expected_type is not None and actual['dxfName'] == expected_type, label + '该梯型的原生对象类尚未验证或类型不符')
        handle = actual['handle']
        require(isinstance(handle,str) and re.fullmatch('[1-9A-F][0-9A-F]*',handle)
                and handle not in handles, label + '无有效独立对象句柄')
        handles.add(handle)
        if design['type'] == '双跑楼梯':
            check_double_list(actual)
        for key in ('floor', 'command', 'hand', 'expression'):
            require(actual[key] == design[key], label + key)
        counts = actual['flightRisers']
        require(isinstance(counts,list) and all(type(v) is int for v in counts)
                and counts == design['flightRisers'] and type(actual['totalRisers']) is int
                and actual['totalRisers'] == sum(counts), label + '实际级数与计算不符')
        # Compare public object values. Never round intermediate rises to display precision.
        for key in ('fromLevelMM','toLevelMM','riseMM','goingMM','widthMM','landingMM','wellGapMM','riserMM'):
            require(abs(number(actual[key]) - number(design[key])) <= Fraction('0.1'), label + key)
        require(abs(number(actual['riserMM']) * sum(counts) - number(design['riseMM'])) <= Fraction('0.5'),
                label + '全高不闭合')
        require(len(actual['originMM']) == 2 and all(abs(number(a)-number(b)) <= Fraction('0.5')
                for a,b in zip(actual['originMM'],design['originMM'])), label + '插入点不符')
        angle = (number(actual['rotationDeg']) - number(design['rotationDeg']) + 180) % 360 - 180
        require(abs(angle) <= Fraction('0.01'), label + '楼梯方向不符')
        for key in ('nativeEditVerified','eachFlightEditable','routeAndLandingVerified','cutVerified','oldGraphicsAbsent'):
            require(actual[key] is True, label + key)
    return {'verified': True, 'stairs': len(rows), 'outputSHA256': facts['outputSHA256']}


def cad_script(plan, source, working_copy, output, stair_id):
    """Invoke the real public command in the named working DWG; keep old entities for verification."""
    work = working_copy.resolve(strict=True)
    require(work.suffix.lower() == '.dwg' and not work.samefile(source), '只在单独的工作 DWG 中放置楼梯')
    require(output.suffix.lower() == '.scr', '天正命令脚本扩展名须为 .scr')
    stair = next((r for r in plan['stairs'] if r['id'] == stair_id), None)
    require(stair is not None, '楼梯实例不存在')
    require(stair['command'] in COMMANDS.values(), '命令未登记')
    geometry = ('内外半径 {innerRadiusMM:g}/{outerRadiusMM:g}，圆心角 {sweepDeg:g}，单级转角 {sectorDeg:g}，'
                '量距半径为扶手中心半径 {railCentreRadiusMM:g} 加 {checkOffsetMM:g}，' if stair['type']=='圆弧梯段'
                else '梯井宽 {wellGapMM:g}，')
    panel = ('层高 {riseMM:g}，各跑踢面 {flightRisers}，踏高 {riserMM:.6f}，踏宽 {goingMM:g}，'
             '梯段宽 {widthMM:g}，平台宽 {landingMM:g}，'+geometry+
             '底标高 {fromLevelMM:g}，{expression}，上楼位置{hand}边，方向 {rotationDeg:g} 度，定位点 {originMM}').format(**stair)
    # AutoCAD 2020 SCR uses the local Windows code page. No input string is executable LISP.
    path_literal = json.dumps(work.as_posix().upper(), ensure_ascii=False)
    parameter_literal = json.dumps(panel, ensure_ascii=False)
    expression = ('(if (= (strcase (vl-string-translate (chr 92) "/" (strcat (getvar "DWGPREFIX") '
                  '(getvar "DWGNAME")))) ' + path_literal + ') (progn (princ ' + parameter_literal
                  + ') (initdia) (command "' + stair['command'] + '") '
                  '(while (= 1 (logand 1 (getvar "CMDACTIVE"))) (command pause))) '
                  '(prompt "Wrong working drawing."))')
    data = ('(vl-load-com)\r\n' + expression + '\r\n').encode('gbk')
    with output.open('xb') as stream:
        stream.write(data)
    return {'commandFile': str(output.resolve()), 'command': stair['command'], 'parameters': stair,
            'status': '待在指定工作图的天正面板输入、放置及重开核验'}


def verify_quality_stairs(source_review, readback, drawing):
    """Use the original inventory, not the number of objects the writer happened to create."""
    expected = {r['floor']: r['objects'].get('stairs', []) for r in source_review['floors']}
    require(len({str(f) for f in expected})==len(source_review['floors']), '楼层标识重复')
    if not any(expected.values()) and not source_review.get('stairDesignSpec'):
        return {}
    def bound(owner, key):
        ref = owner.get(key)
        require(isinstance(ref, dict) and digest(ref['path']) == ref['sha256'], '缺少同版专项依据：' + key)
        return ref['path']
    plan = prepare_bound(source_review['sourceSHA256'], bound(source_review, 'stairDesignSpec'))
    actual = load(bound(readback, 'stairDesignReadback'))
    verify(plan, drawing, actual)
    groups = source_review.get('stairMembers', {})
    targets = {}
    require(set(groups) == {r['id'] for r in plan['stairs']}, '应有楼梯实例与计算输入不符')
    for floor, members in expected.items():
        used = []
        for stair in actual['stairs']:
            if str(stair['floor']) == str(floor):
                group = groups[stair['id']]
                require(isinstance(group, list) and group, '楼梯缺少源对象关联')
                used.extend(group)
                targets.update({(floor, member): stair['handle'] for member in group})
        require(len(used) == len(set(used)) and sorted(used) == sorted(members), f'楼梯源对象覆盖不符：{floor}')
    require({str(r['floor']) for r in actual['stairs']} <= {str(f) for f in expected}, '梯位不属于原图楼层')
    return targets


def job_inputs(source, project=None, required_rules=()):
    if project:
        for line in Path(project).read_text('utf-8-sig').splitlines():
            if line.lstrip().startswith('FILE '):
                require(shlex.split(line)[:2] != ['FILE', 'indoorStairs'],
                        '本次写图提供了旧踏步句柄清单。请改用按层高计算的 .stair-design.json。')
    spec = Path(source).with_suffix('.stair-design.json')
    if not spec.is_file():
        rules = (required_rules.replace(',', ' ').split() if isinstance(required_rules, str) else required_rules) or ()
        require(not set(rules).intersection({'SE01','SE03','SE07','SE14','SE23'}), '本次指定楼梯规则，缺少按层高的楼梯设计输入')
        return {}
    return {str(spec.resolve()): prepare(source, spec)['designSHA256']}


def precheck_source_stairs(source_hash, bindings, proof, frames):
    """Use an existing source-bound survey before opening the CAD writer."""
    if not frames:
        return
    require(proof.get('drawingSHA256')==source_hash, '楼梯预检与原图指纹不符')
    keys=set()
    for row in proof.get('entities',[]):
        if row.get('type') not in ('TDbRectStair','TDbArcStair') or row.get('visible') is False:
            continue
        h=row.get('object') or row.get('handle')
        box=row.get('bounds',[])
        if len(box)==2 and all(isinstance(p,list) and len(p)>=2 for p in box):
            box=[*box[0][:2],*box[1][:2]]
        if not h or len(box)!=4 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in box):
            continue
        if sum(b[0]<=box[0]<=box[2]<=b[2] and b[1]<=box[1]<=box[3]<=b[3] for b in frames.values())==1:
            keys.add(h)
    if keys:
        require(bindings,'写图前已在采用图幅内实测到原生楼梯，缺少按层高计算输入：'+', '.join(sorted(keys)))
        spec,=bindings
        adopted={k for stair in load(spec)['stairs'] for k in stair.get('inventoryKeys',[])}
        require(keys<=adopted,'楼梯计算输入缺原图梯段：'+', '.join(sorted(keys-adopted)))


def check_candidate(source, frozen, drawing):
    spec = Path(source).resolve().with_suffix('.stair-design.json')
    if str(spec) not in frozen:
        require(not spec.exists(), '作业冻结后新增了楼梯输入，请重新准备')
        return
    require(frozen[str(spec)] == digest(spec), '冻结后楼梯输入发生变化')
    verify(prepare(source, spec), drawing, load(Path(drawing).with_suffix('.stair-readback.json')))


def check_inventory(source_hash, bindings, report):
    """Recognized stairs in a full-plan original inventory make the specialist scope mandatory."""
    if not report:
        return
    folder = Path(report)
    inventory, flights = folder/'plan-source-inventory.json', folder/'indoor-stairs.json'
    if inventory.is_file():
        facts = load(inventory)
        require(facts['sourceSHA256'] == source_hash, '原图楼梯清点与输入版本不符')
        stairs = [r for r in facts['items'] if r.get('scope') == 'stair']
        require(not stairs or bindings, '原图已清点到楼梯，缺少按层高计算输入：' + ', '.join(str(r.get('source')) for r in stairs))
        if stairs:
            spec, = bindings
            declared = [key for stair in load(spec)['stairs'] for key in stair.get('inventoryKeys',[])]
            require(len(declared) == len(set(declared)), '多个楼梯实例重复认领原图同一清点项')
            missing = {str(r['source']) for r in stairs if r.get('source')} - set(declared)
            require(not missing, '计算输入漏接原图梯位：' + ', '.join(sorted(missing)))
    if flights.is_file():
        facts = load(flights)
        require(facts['sourceSHA256'] == source_hash, '逐跑清点与输入版本不符')
        require(not facts.get('flights') or bindings, '逐跑清点已有楼梯，缺少按层高计算输入')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='mode', required=True)
    for name in ('prepare','native-job','cad-script','collect','verify'):
        cmd = sub.add_parser(name)
        cmd.add_argument('--source', required=True, type=Path)
        cmd.add_argument('--spec', required=True, type=Path)
        if name in ('verify','collect'):
            cmd.add_argument('--drawing', required=True, type=Path)
            if name == 'verify':
                cmd.add_argument('--readback', required=True, type=Path)
            else:
                cmd.add_argument('--review', required=True, type=Path)
                cmd.add_argument('--out', required=True, type=Path)
        elif name in ('native-job', 'cad-script'):
            cmd.add_argument('--working-copy', required=True, type=Path)
            cmd.add_argument('--id', required=True)
            cmd.add_argument('--out', required=True, type=Path)
    args = cli.parse_args()
    try:
        result = prepare(args.source, args.spec)
        if args.mode == 'verify':
            result = verify(result, args.drawing, load(args.readback))
        elif args.mode == 'collect':
            result = collect(result, args.drawing, load(args.review))
            with args.out.open('xb') as stream:
                stream.write(json.dumps(result, ensure_ascii=False, indent=2).encode('utf8'))
        elif args.mode == 'cad-script':
            result = cad_script(result, args.source, args.working_copy, args.out, args.id)
        elif args.mode == 'native-job':
            result = native_job(result, args.source, args.spec, args.working_copy, args.out, args.id)
    except (KeyError, TypeError, ValueError, ArithmeticError, OSError) as exc:
        cli.exit(2, f'楼梯专项未通过：{exc}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


def native_job(plan, source, spec, working, output, stair_id):
    target = working.resolve(strict=True)
    require(target.suffix.lower() == '.dwg' and not target.samefile(source), '须指定独立的工作副本')
    selected = next((r for r in plan['stairs'] if r['id'] == stair_id), None)
    require(selected and selected['command'] == 'TRStair', '当前自动填参适配适用于矩形双跑')
    require(output.suffix.lower() == '.json', '参数任务须写到新的 JSON 文件')
    data = dict(contract='plan.stair-native-job.v1', source=str(source.resolve()), spec=str(spec.resolve()),
                working=str(target), sourceSHA256=plan['sourceSHA256'], designSHA256=plan['designSHA256'],
                stair=selected)
    encoded = json.dumps(data, ensure_ascii=False, indent=2).encode('utf8')
    with output.open('xb') as stream:
        stream.write(encoded)
    return dict(job=str(output.resolve()), command='PLANSTAIRPLACE', nativeCommand='TRStair', stair=selected)


if __name__ == '__main__':
    main()
