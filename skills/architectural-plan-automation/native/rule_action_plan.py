"""Report rule applicability and gaps before a native step. This planner never grants publication."""
from pathlib import Path

# Native id/action pairs below come from the current PlanRuleCatalog.h dispatcher.
# A registration is a source capability. A saved object, trace or PDF must establish use in a job.
SOURCE_DISPATCH_SHA256 = 'ADA0C1ABE172C990A28370ECD08801DB619858E450BB2CD2487AC73F9627D481'
REGISTERED = {
    'annotation-root-readback': frozenset('Y02'.split()),
    'axis-label-readback': frozenset('A02 A03 A12'.split()),
    'axis-line-readback': frozenset('A10 A11'.split()),
    'axis-occupancy-readback': frozenset('A26'.split()),
    'axis-paper-lead-readback': frozenset('A13'.split()),
    'axis-side-readback': frozenset('A05 A20'.split()),
    'axis-source-geometry-review': frozenset('A08'.split()),
    'axis-source-service-readback': frozenset('A01 A04 A23 A24 A16 A17'.split()),
    'balcony-edge-readback': frozenset('D29'.split()),
    'bathroom-door-suppression': frozenset('D14'.split()),
    'current-plan-final-readback': frozenset('G09 A28 D23 L08 N06 S01 Y10 O09 D31 QA11'.split()),
    'deferred-project-input': frozenset('C19 X01 X05'.split()),
    'detail-input-inventory': frozenset('B01 B05 B07 B08 B11 C05 C06 C07 C12 C13 C14 C15 C16 C17 C18'.split()),
    'detail-note-readback': frozenset('B02 B03 B09 B10 Q08'.split()),
    'dimension-clearance': frozenset('D18'.split()),
    'dimension-style': frozenset('G04'.split()),
    'door-jamb-assessment': frozenset({'D13', 'TL11'}),
    'entrance-inventory': frozenset('C01'.split()),
    'entrance-step': frozenset('C02 C03 C04 C08 C11 C20 TL01 SE22'.split()),
    'floor-axis-registration': frozenset('A27 A32'.split()),
    'floor-datum-readback': frozenset('B04 SE02'.split()),
    'furniture-normalization': frozenset('Y09 NC08 NC10 NC11 NC12 NC13 NC14 NC15 NC16 NC17 NC18 QA04 QA05'.split()),
    'native-source-cleanup': frozenset('NC05 NC06 NC07 NC09 NC19'.split()),
    'net-area': frozenset('Q05'.split()),
    'opening-caption-readback': frozenset('O02 O03 O04 O06 O07 L01 L02 L03 L04 L05 L07 Q04 TL02'.split()),
    'template-layer-readback': frozenset({'Y01'}),
    'perimeter-placement': frozenset({'A14', 'D09'}),
    'opening-combination-readback': frozenset('C09 C10 NC01 NC02 NC03 NC04'.split()),
    'perimeter-chain-readback': frozenset('D01 D02 D03 D08 D10 D11'.split()),
    'perimeter-source-reconciliation': frozenset('D04 D06'.split()),
    'plan-command-evidence': frozenset('T02 T04'.split()),
    'plan-delivery-reconciliation': frozenset('Q06 Q10 QA01 QA02 QA03 QA06 QA07'.split()),
    'plan-diagnostics': frozenset('T06'.split()),
    'plan-generate-applicability': frozenset('G07 A06 O08 S07 B06 P08 P09 P10 X02 X03 X04 QA08'.split()),
    'plan-host-verification': frozenset('T03 Q09'.split()),
    'plan-input-readback': frozenset('G03 G05 T07 Y03 P02 Q02'.split()),
    'plan-mask-readback': frozenset('D19'.split()),
    'plan-names': frozenset('N01 N02 N03'.split()),
    'projection-frame': frozenset('Y07 Y08'.split()),
    'publication-readback': frozenset('G01 G02 T01 T05 G08 P04 P06 P07 Q01'.split()),
    'roof-plan-native': frozenset('A29'.split()),
    'source-annotation-readback': frozenset('G06 Y06'.split()),
    'source-bound-axis-details': frozenset('A18 A19 A21 A22 A15 D07'.split()),
    'source-bound-drawing-audit': frozenset('TL07'.split()),
    'source-geometry-regularization': frozenset('R01 R02 R03 R04 R05'.split()),
    'stair-flight': frozenset('SE01 SE03 SE07 SE08 SE10 SE11 SE14 SE15 SE16 SE18 SE19 SE23'.split()),
    'vertical-core-native': frozenset('SE04 SE05 SE09 SE12 SE17 SE20'.split()),
}

STEPS = {
    'source-inventory': 'G03 G05 G06 D24 D30 NC09'.split(),
    'axis-and-perimeter': 'A14 A18 A22 A24 A26 A27 A28 A29 A30 A31 A32 D01 D02 D03 D04 D05 D06 D07 D08 D09 D10 D11 D27 D28 D31 Y01 Y07 Y10 QA10'.split(),
    'typography-and-layers': 'G04 N06 L08 Y01 Y02 Y04 Y07 Y10'.split(),
    'floor-datums-and-heights': 'B04 SE02 P06'.split(),
    'source-opening-information': 'O01 O02 O03 O04 O05 O06 O07 O09 L08 D31 QA11'.split(),
    'column-adoption': 'NC09 D28 A15 A18'.split(),
    'furniture-and-fill': 'Y09 NC06 NC08 NC10 NC11 NC12 NC13 NC14 NC15 NC16 NC17 NC18 QA04 QA05'.split(),
    'annotation-cleanup': 'G06 D23 D24 D30 S01 Y10'.split(),
    'paper-frames': 'A14 Y01 Y07 Y08 P03 P04'.split(),
    'perimeter-preservation-readback': 'A32 D01 D09 D24 D30'.split(),
    'delivery': 'G09 P04 P06 Q01 Q06 Q10 QA01 QA02'.split(),
}
# Broader chapter assignments identify where to review a conditional rule. They do not request
# any geometry change, reinstate retired interior measurements or assert that a trigger exists.
def ids(family, first, last):
    return [f'{family}{n:02}' for n in range(first,last+1)]


STEPS['axis-and-perimeter'] += [k for k in ids('A',1,32) if k not in STEPS['axis-and-perimeter']]
STEPS['source-opening-information'] += [k for k in ids('O',1,9) if k not in STEPS['source-opening-information']]
STEPS['typography-and-layers'] += [k for k in (ids('L',1,8)+ids('N',1,6)+ids('Y',1,10)) if k not in STEPS['typography-and-layers']]
STEPS['delivery'] += [k for k in (ids('P',1,10)+ids('Q',1,10)+ids('QA',1,11)) if k not in STEPS['delivery']]
STEPS.update({
    'input-applicability': ids('G',1,9)+ids('T',1,7)+ids('X',1,5),
    'interior-dimension-applicability': ids('D',12,26)+['D28','D29','D30','QA09','TL08','TL09','TL10','TL11'],
    'room-and-building-areas': ids('S',1,10),
    'actual-component-and-opening-geometry': ids('R',1,5)+ids('NC',1,20),
    'detail-location-and-project-inputs': ids('B',1,11)+ids('C',1,20),
    'entrance-and-annotation-controls': ids('TL',1,11),
    'stairs-and-elevators': ids('SE',1,23),
})


ROUTES = {
    'generate': tuple(STEPS), 'revise': tuple(STEPS),
    'template-finalize': ('source-inventory','annotation-cleanup','typography-and-layers','floor-datums-and-heights','perimeter-preservation-readback','paper-frames','delivery'),
    'building-axis-repair': ('column-adoption','axis-and-perimeter','delivery'),
    'column-repair': ('column-adoption','axis-and-perimeter','delivery'),
    'dimension-rebuild': ('source-inventory','annotation-cleanup','axis-and-perimeter','typography-and-layers','delivery'),
    'wall-height': ('floor-datums-and-heights','delivery'),
    'typography-finalize': ('typography-and-layers','delivery'),
    'joint-annotations': ('typography-and-layers','axis-and-perimeter','delivery'),
    'control-frames': ('paper-frames','delivery'),
    'furniture-normalize': ('furniture-and-fill','delivery'),
    'plan-fill-cleanup': ('furniture-and-fill','delivery'),
    'column-probe': ('column-adoption',),
    'design-source-probe': ('source-opening-information',),
}
# These mode names are read-only for rule execution. Proof printing writes only the proof copy.
READ_ONLY = {'audit','building-axis-inspect','design-source-audit','table-visibility-probe','elevation-proof-plot'}
INSPECT_FLAGS = {'wall-height':'wallInspect','typography-finalize':'typographyInspect','joint-annotations':'jointInspect',
                 'column-probe':'columnInspectOnly','furniture-normalize':'furnitureInspect'}
# These nonce-only developer commands operate on isolated fixtures or close an owned host.
# They cannot certify a production drawing or satisfy a requested production rule.
INTERNAL_PROBES = {'fixture','column-fixture','final-regression-fixture','axis-edit-trial',
                   'typography-width-probe','owned-cleanup'}
# These are common obligations of the named step, not a declaration that every possible object exists.
STEP_OBLIGATIONS = {
    'source-inventory': {'G05','G06'}, 'axis-and-perimeter': {'A14','A32','D01','D09'},
    'typography-and-layers': {'Y01','Y10','N06','L08'},
    'floor-datums-and-heights': {'B04','SE02'}, 'source-opening-information': {'O09'},
    'column-adoption': {'NC09'}, 'furniture-and-fill': {'Y09','NC06','NC08','NC11','NC15','NC16','NC17'},
    'annotation-cleanup': {'G06','D23','S01'}, 'paper-frames': {'A14','Y07','Y08'}, 'delivery': {'G09','P06'},
    'perimeter-preservation-readback': {'A32','D01','D09'},
}
# Full-production routes may depend on an unconfirmed design source or an absent component.
# An inferred step is not itself evidence that every conditional rule has a trigger in the drawing.
ROUTE_OBLIGATIONS = {
    'generate': {'G05','G06','G09','P04','P06','A14','D01','D09','D31','Y01','Y08','QA11'},
    'revise': {'G05','G06','G09','P04','P06','A14','D01','D09','D31','Y01','Y08','QA11'},
    'building-axis-repair': {'A14','A26','A27','A32','D01','D09','D31','Y01','P06'},
    'column-repair': {'NC09','D28','A14','D01','D09','D31','Y01','P06'},
    'dimension-rebuild': {'A14','D01','D09','D30','Y01','Y10','P06'}, 'wall-height': {'B04','SE02'},
    'typography-finalize': {'N06','L08','Y01','Y10'},
    'template-finalize': {'N06','L08','Y01','Y08','Y10','A14','D09','P04','P06'},
    'joint-annotations': {'Y01','Y10'}, 'control-frames': {'A14','Y01','Y07'},
    'furniture-normalize': {'Y09','NC17'}, 'plan-fill-cleanup': {'NC06'},
    'column-probe': {'NC09'}, 'design-source-probe': {'O09'},
}


DIMENSION_WRITERS = {'generate', 'revise', 'template-finalize', 'dimension-rebuild'}


def dimension_witnesses(facts, adoption, plain=None):
    """Freeze positive source witnesses; a missing witness never certifies non-applicability."""
    if facts['sourceSHA256'] != adoption['sourceSHA256']:
        raise ValueError('尺寸适用性清点与当前源图指纹不符')
    replacement, openings = set(), set()
    if adoption.get('perimeterSourceBinding') == facts['sourceSHA256']:
        replacement.update(r['source'] for r in adoption.get('perimeterSourceDimensions', []))
    for row in (plain or {}).get('dimensions', []):
        if row.get('side') in (0, 1, 2, 3):
            replacement.add(row['source'])
    replacement.update(d['source'] for d in facts.get('dimensions', []) if len(d.get('stations', [])) >= 2)
    # Source geometry determines applicability only, never new dimension values.
    roots = facts.get('scopeObjectSnapshot', {}).get('roots', {})
    tol = .01 / (facts.get('unitMM') or 1.)
    for view in facts.get('views', []):
        walls = [w for w in view.get('walls', []) if len(w.get('points', [])) == 2]
        if not walls:
            continue
        points = [p for wall in walls for p in wall['points']]
        bounds = [min(p[i] for p in points) for i in (0,1)] + [max(p[i] for p in points) for i in (0,1)]
        for handle, obj in roots.items():
            props = obj.get('properties', {})
            box = obj.get('bounds')
            if (props.get('type') not in ('TDbOpening', 'TDbGroupOpening') or props.get('visible') is not True
                    or obj.get('layout', '').lower() != 'model' or not box or len(box) != 2):
                continue
            for wall in walls:
                a, b = wall['points']
                for n in (0,1):
                    if (abs(a[n]-b[n]) <= tol and min(abs(a[n]-bounds[n]), abs(a[n]-bounds[n+2])) <= tol
                            and box[0][n]-tol <= a[n] <= box[1][n]+tol
                            and min(a[1-n], b[1-n])-tol <= box[0][1-n] <= box[1][1-n] <= max(a[1-n], b[1-n])+tol):
                        openings.add(handle)
    for door in (plain or {}).get('perimeterOpeningSources', []):
        openings.add(door)
    return {'D24': sorted(openings), 'D30': sorted(replacement | openings)}


def check_reopened_dimension_rules(skill, mode, folder, source_sha, output_sha):
    """Recheck any later native observations, including recessed facades and resumed jobs."""
    if mode not in DIMENSION_WRITERS or not folder:
        return
    import json
    folder = Path(folder)
    witnesses = {'D24': set(), 'D30': set()}
    for name in ('perimeter-source-reconciliation.json', 'source-dimension-disposition.json'):
        path = folder / name
        if not path.exists():
            continue
        data = json.loads(path.read_text('utf-8-sig'))
        if (data.get('sourceSHA256') != source_sha or data.get('savedReopened') is not True
                or data.get('outputSHA256', output_sha) != output_sha):
            raise ValueError('最终尺寸对账与本作业版本不同：' + name)
        for side in data.get('sides', []):
            witnesses['D24'].update(side.get('sourceOpenings', []))
            witnesses['D30'].update(handle for handle in side.get('selectedChains', []) if handle)
        for row in data.get('dimensions', []):
            if row.get('disposition') in ('replaced', 'rebuilt-perimeter'):
                witnesses['D30'].add(row['source'])
    if any(witnesses.values()):
        entry_rule_preflight(skill, mode, {'sourceDimensionWitnesses': {k: sorted(v) for k, v in witnesses.items()}})


def status(key, source):
    if source['state'] in ('paused','retired'):
        return source['state'], None
    action = source['action']
    if action in ('changed','unclassified'):
        return 'needs-rule-mapping', None
    if action in ('scope-policy-pending-runtime','template-rule-pending-runtime'):
        return 'unsupported-action', None
    if action == 'storey-stair-design' and key in {'SE01','SE03','SE07','SE14','SE23'}:
        return 'registered-in-skill-script', 'native/stair_design.py'
    if key in REGISTERED.get(action, ()):
        return 'registered-in-native-source', action
    return 'native-handler-unconfirmed', None


def mode_action_plan(mode, contract, *, target_rules=(), configuration=None, steps=None):
    """Plan a named mode or a selected writer step without treating registration as execution."""
    configuration = configuration or {}
    normalized_mode = (mode or 'revise').lower()
    targets = set(target_rules.replace(',', ' ').split() if isinstance(target_rules,str) else target_rules)
    read_only = normalized_mode in READ_ONLY or (
        normalized_mode in INSPECT_FLAGS and str(configuration.get(INSPECT_FLAGS[normalized_mode], '0')) == '1')
    declared_steps = ROUTES.get(normalized_mode, ())
    known_mode = normalized_mode in ROUTES or read_only or normalized_mode in INTERNAL_PROBES
    if isinstance(steps,str):
        steps = (steps,)
    selected_steps = list(dict.fromkeys(declared_steps if steps is None else steps))
    active_steps = [s for s in selected_steps if s in declared_steps and not read_only]
    skipped_steps = [s for s in selected_steps if s not in declared_steps]
    required = set(ROUTE_OBLIGATIONS.get(normalized_mode,())) if steps is None else set()
    for step in active_steps:
        required.update(STEP_OBLIGATIONS.get(step,()))
    source_witnesses = configuration.get('sourceDimensionWitnesses', {})
    if not read_only and normalized_mode in DIMENSION_WRITERS:
        required.update(code for code in ('D24', 'D30') if source_witnesses.get(code))
    required.update(targets)
    adapter = {}
    if normalized_mode == 'generate' and configuration.get('projectAdapterSource'):
        from source_adapter_actions import registered_actions
        adapter = registered_actions(Path(__file__).resolve().parents[1], configuration)
    rows = {}
    pending_before_write = []
    conditional_before_write = []
    missing_targets = sorted(targets - contract['rules'].keys())
    for key, source in contract['rules'].items():
        mapping,handler = status(key,source)
        # A check-only adapter can never satisfy a required native writer.
        original_handler = handler
        if source.get('skillAudit') and normalized_mode in ('generate','revise','review'):
            from rule_observations import registered
            audit_handler = registered(key,source)
            if audit_handler:
                mapping,handler='registered-in-skill-audit',audit_handler
        action = source['action']
        if key in adapter and adapter[key]['ruleTextSHA256'] == source['textSHA256']:
            mapping, handler = 'registered-in-source-bound-native-adapter', adapter[key]['handler']
        attached_steps = [step for step in active_steps if key in STEPS[step]]
        requested = key in targets
        manual_input = action=='deferred-project-input'
        deferred = action=='plan-generate-applicability'
        if mapping in ('paused','retired'):
            applies='paused'
            reason='主汇编将本条暂停或退役。'
        elif read_only:
            applies='observe'
            reason='当前分支只读或按已有框打印校核，未安排建筑图写入。'
        elif not known_mode:
            applies='unknown'
            reason='当前模式的步骤适用范围尚未登记；保留明确目标。'
        elif key in required:
            applies='required'
            if manual_input:
                reason='须按本规则取得项目确认输入或逐项说明本次适用性。'
            elif deferred:
                reason='需先按当前任务与图纸确认触发条件；既有登记仅能提供适用性记录。'
            elif not attached_steps:
                reason='已指定本条，但当前模式或步骤没有可确认的调度位置；须补相应专项执行或逐项说明。'
            elif not handler:
                reason='当前步骤要求本条，当前正文或原生动作缺少可核实的登记。'
            else:
                reason='已登记动作，尚待本次实际调用、对象与独立读回。'
        elif attached_steps or (manual_input and normalized_mode in ('generate','revise')):
            applies='unknown'
            reason='按本次范围、部位或项目输入确认适用性；启动时没有对象级触发证据。'
        else:
            applies='observe'
            reason='所选步骤未把本条列为必需动作，保留目录及专项证据。'
        entry={'ruleId':key,'applicability':applies,'requested':requested,'steps':attached_steps,
               'state':source['state'],'catalogAction':action,'declaredAction':source['declaredAction'],
               'handlerIdentity':handler,'mappingStatus':mapping,'pendingReason':reason,'executed':None}
        rows[key]=entry
        if mapping=='registered-in-skill-audit':
            entry['capability']='independent-check'
            if applies=='required' and not original_handler:
                entry['pendingReason']='已登记独立核查，不能用核查代替指定的原生写入。'
        if not read_only and known_mode and applies=='required' and (not handler or not attached_steps or manual_input or deferred or (mapping=='registered-in-skill-audit' and not original_handler)):
            pending_before_write.append(entry)
        elif not read_only and applies=='unknown' and attached_steps and (not handler or manual_input or deferred):
            conditional_before_write.append(entry)
    return {'mode':normalized_mode,'readOnlyForPlanRules':read_only,'knownMode':known_mode,
            'sourceDispatcherSHA256':SOURCE_DISPATCH_SHA256,'masterSHA256':contract['masterSHA256'],
            'catalogSHA256':contract['catalogSHA256'],'scheduledSteps':active_steps,'stepsOutsideMode':skipped_steps,
            'requestedRulesOutsideCatalog':missing_targets,'sourceDimensionWitnesses':source_witnesses,'rules':rows,
            'knownCoverage':{'catalogRules':len(rows),'sourceRegistered':sum(r['handlerIdentity'] is not None for r in rows.values()),
                             'independentCheckOnly':sum(r['mappingStatus']=='registered-in-skill-audit' for r in rows.values()),
                             'required':sum(r['applicability']=='required' for r in rows.values()),
                             'requiredSourceRegistered':sum(r['applicability']=='required' and r['handlerIdentity'] is not None for r in rows.values()),
                             'mappingGapsVisibleBeforeAffectedSteps':sum(r['mappingStatus'] in ('unsupported-action','needs-rule-mapping','native-handler-unconfirmed') for r in pending_before_write+conditional_before_write),
                             'executionObserved':False},
            'pendingBeforeWrite':pending_before_write,'conditionalBeforeWrite':conditional_before_write,
            'requestedPausedOrRetired':[r['ruleId'] for r in rows.values() if r['requested'] and r['applicability']=='paused'],
            'hardBlockAllModes':False,'allRulesPassed':None}


def execution_blockers(plan):
    """Enforce known prerequisites for every write, independent of delivery labels."""
    if plan['readOnlyForPlanRules']:
        return []
    result = list(plan['pendingBeforeWrite'])
    if not plan['knownMode']:
        result.append(dict(ruleId='ENTRY',pendingReason='当前写图模式没有已登记的执行范围。'))
    for code in plan['requestedRulesOutsideCatalog']:
        result.append(dict(ruleId=code,pendingReason='指定规则不在当前主汇编，不能另编规则继续。'))
    for code in plan['requestedPausedOrRetired']:
        result.append(dict(ruleId=code,pendingReason='指定规则已暂停或退役，不能作为写入依据。'))
    return result


def entry_rule_preflight(skill,mode,configuration=None,*,enforce=True):
    from rule_execution_contract import load_rule_contract
    configuration=configuration or {}
    plan=mode_action_plan(mode,load_rule_contract(skill),configuration=configuration,
                          target_rules=configuration.get('requiredRules',()))
    blockers=execution_blockers(plan)
    plan['writeBlocked']=bool(blockers)
    plan['entryBlockers']=blockers
    if blockers and enforce:
        raise ValueError('E_RULE_EXECUTION: '+ '; '.join(r['ruleId']+': '+r['pendingReason'] for r in blockers))
    return plan


def normalize_required_rules(value):
    items=value.replace(',', ' ').split() if isinstance(value,str) else value or ()
    if not all(isinstance(item,str) and item.strip()==item and item for item in items):
        raise ValueError('指定规则必须是当前规则编号')
    return tuple(sorted(set(items)))


def stage_required_rules(mode,parent_required):
    scheduled={key for step in ROUTES.get(mode,()) for key in STEPS[step]}
    return tuple(key for key in normalize_required_rules(parent_required) if key in scheduled)
