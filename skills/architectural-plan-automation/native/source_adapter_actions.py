"""Bind SourcePlan measured dimension operations to active rules and a frozen plan spec."""
from pathlib import Path

from plan_runtime_identity import digest, read


def registered_actions(runtime, configuration):
    runtime = Path(runtime)
    source = configuration['projectAdapterSource']
    spec_arg = configuration.get('planSpec')
    directory = runtime / 'assets/source-plan'
    plan_path = Path(spec_arg).resolve(strict=True) if spec_arg else (directory / 'plan.json')
    manifest = read(plan_path)
    if manifest['sourceSHA256'] != source:
        raise ValueError('项目尺寸采用属于其他源图')
    by_key = {row['key']: row for row in manifest.get('dimensions', [])}

    writer_dll = runtime / 'tools/SourcePlan.dll'
    level_arx = runtime / 'tools/SourcePlanLevel.arx'
    if not writer_dll.is_file() or not level_arx.is_file():
        raise ValueError('缺少 SourcePlan.dll 或 SourcePlanLevel.arx 原生执行模块')

    explicit_proof = configuration.get('actionsProof')
    if explicit_proof:
        proof_path = Path(explicit_proof).resolve(strict=True)
    elif not spec_arg:
        proof_path = directory / 'actions.json'
    else:
        proof_path = None
    if proof_path is not None and proof_path.is_file():
        proof = read(proof_path)
        expected = {
            'sourceSHA256': source,
            'writerSHA256': digest(writer_dll),
            'levelWriterSHA256': digest(level_arx),
            'planSHA256': digest(plan_path),
            'ruleSourceSHA256': digest(runtime / 'assets/plan-policy/all-plan-rules.json'),
        }
        if any(proof.get(k) != v for k, v in expected.items()):
            raise ValueError('逐侧尺寸规则与本项目的原图、实体写入器或编排发生变化')

    from rule_execution_contract import load_rule_contract
    native_rules = load_rule_contract(runtime)['rules']
    actions = {}
    for code, keys in configuration.get('sourceDimensionWitnesses', {}).items():
        if not keys:
            raise ValueError('尺寸动作范围为空 ' + code)
        if proof_path is not None and proof_path.is_file():
            accepted = read(proof_path)['actions'][code]
            if (
                accepted['handler'] != 'SourcePlan.Dimension'
                or accepted['ruleTextSHA256'] != native_rules[code]['textSHA256']
                or set(keys) != set(accepted['keys'])
            ):
                raise ValueError('尺寸动作范围或规则文本变化 ' + code)
        if any(k not in by_key for k in keys):
            raise ValueError('源洞口、测点及尺寸动作不能对账')
        actions[code] = {
            'handler': 'SourcePlan.Dimension',
            'ruleTextSHA256': native_rules[code]['textSHA256'],
            'keys': list(keys),
        }
    return actions
