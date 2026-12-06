"""Match the native review's paper receipts to the frozen layouts and reopened AC systems."""
from pathlib import Path

from plan_runtime_identity import digest, read
from plotted_caption_heights import caption_layout


def validate_ac_print(paper, systems, layouts, plots, drawing):
    receipt = read(plots / 'result.json')
    if receipt.get('sourceSHA256') != digest(drawing) or receipt.get('layouts') != list(layouts):
        raise ValueError('空调实打与冻结 DWG 或图幅不一致')
    expected = {}
    for system in systems:
        room = system['roomList'][0]
        layout = caption_layout(room.get('view', room.get('floor')), layouts)
        key = (layout, system['block'])
        if key in expected:
            raise ValueError(f'应核机组重复：{layout}/{key[1]}')
        expected[key] = ('AC', 'KD') if system.get('hole') or system.get('kdBounds') else ('AC',)
    if not isinstance(paper, list):
        raise ValueError('空调实打缺字框记录清单')
    seen = set()
    for record in paper:
        if not isinstance(record, dict):
            raise ValueError('空调实打字框记录格式错误')
        key = (record.get('layout'), record.get('block'))
        if key not in expected or key in seen:
            raise ValueError(f'空调实打字框对应机组或图幅错误，或重复登记：{key}')
        seen.add(key)
        layout, block = key
        sheet = f'sheet-{layouts.index(layout)+1}.pdf'
        pdf_sha = receipt.get('products', {}).get(sheet)
        if not pdf_sha or record.get('pdfSHA256') != pdf_sha or digest(plots / sheet) != pdf_sha:
            raise ValueError(f'空调实打 PDF 指纹不符：{layout}/{block}')
        labels = record.get('letterInk')
        for label in expected[key]:
            ink = labels.get(label) if isinstance(labels, dict) else None
            if not isinstance(ink, dict) or ink.get('coverage') != 'measured':
                raise ValueError(f'空调实打字框缺项或未能独立辨识：{layout}/{block}/{label}')
            pixels = ink.get('visibleOtherLayerPixels')
            if type(pixels) is not int or pixels != 0:
                raise ValueError(f'空调实打字框缺可见异层墨迹计数或存在干涉：{layout}/{block}/{label}')
    if set(expected) != seen:
        missing = ', '.join(f'{layout}/{block}' for layout, block in sorted(expected.keys() - seen))
        raise ValueError('空调实打缺应核机组：' + missing)


def read_depth_print(reference, drawing, layouts):
    path = Path(reference['path'])
    if digest(path) != reference['sha256']:
        raise ValueError('纸面防撞回执指纹不符')
    proof = read(path)
    if proof.get('drawingSHA256') != digest(drawing) or proof.get('checkedLayouts') != list(layouts):
        raise ValueError('纸面防撞回执与冻结图纸、图幅不一致')
    if type(proof.get('verified')) is not bool or not isinstance(proof.get('collisions'), list):
        raise ValueError('纸面防撞回执缺少结论或碰撞记录')
    if proof['verified'] != (not proof['collisions']):
        raise ValueError('纸面防撞回执结论与碰撞记录不一致')
    return proof
