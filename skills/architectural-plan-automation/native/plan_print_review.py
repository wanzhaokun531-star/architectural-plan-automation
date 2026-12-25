"""Match the native review's paper receipts to the frozen layouts and reopened AC systems."""
from pathlib import Path
import math

from plan_runtime_identity import digest, read
from plotted_caption_heights import caption_layout


def validate_ac_print(paper, systems, layouts, plots, drawing):
    receipt = read(plots / 'result.json')
    if receipt.get('sourceSHA256') != digest(drawing) or receipt.get('layouts') != list(layouts):
        raise ValueError('空调实打与冻结 DWG 或图幅不一致')
    expected = {}
    adjusted = set()
    for system in systems:
        room = system['roomList'][0]
        layout = caption_layout(room.get('view', room.get('floor')), layouts)
        key = (layout, system['block'])
        if key in expected:
            raise ValueError(f'应核机组重复：{layout}/{key[1]}')
        expected[key] = ('AC', 'KD') if system.get('hole') or system.get('kdBounds') else ('AC',)
        if system.get('outdoorLabelLayout'):
            adjusted.add(key)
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
        if record.get('viewportCoverage') != 'measured':
            raise ValueError(f'空调实打未核实际视口：{layout}/{block}')
        def verify_labels(labels):
            for label in expected[key]:
                ink = labels.get(label) if isinstance(labels, dict) else None
                if not isinstance(ink, dict) or ink.get('coverage') != 'measured':
                    raise ValueError(f'空调实打字框缺项或未能独立辨识：{layout}/{block}/{label}')
                pixels = ink.get('visibleOtherLayerPixels')
                if type(pixels) is not int or pixels != 0:
                    raise ValueError(f'空调实打字框缺可见异层墨迹计数或存在干涉：{layout}/{block}/{label}')
                if label == 'AC' and key in adjusted:
                    gap = ink.get('templateStrokeGapMM')
                    if type(gap) not in (float, int) or not math.isfinite(gap) or gap <= 0:
                        raise ValueError(f'框内排版后的 AC 缺少字形与模板线的正净距：{layout}/{block}')
                    proof = ink.get('templateStrokeVisibility')
                    if not isinstance(proof, dict):
                        raise ValueError(f'缺少 AC 最终纸面逐笔可见性记录：{layout}/{block}')
                    paths = proof.get('pathCount')
                    samples = proof.get('sampleCount')
                    visible = proof.get('visibleSampleCount')
                    if (any(type(n) is not int for n in (paths, samples, visible))
                            or not 0 < paths <= samples or visible != samples or proof.get('rasterScale') != 10):
                        raise ValueError(f'AC 最终纸面存在未核实的字形笔画：{layout}/{block}')
        verify_labels(record.get('letterInk'))
        samples = record.get('viewports')
        if not isinstance(samples, list) or not samples:
            raise ValueError(f'空调实打缺少逐视口墨迹记录：{layout}/{block}')
        handles = set()
        for sample in samples:
            handle = sample.get('viewport') if isinstance(sample, dict) else None
            if not isinstance(handle, str) or not handle or handle in handles:
                raise ValueError(f'空调实打视口标识缺失或重复：{layout}/{block}')
            handles.add(handle)
            verify_labels(sample.get('letterInk'))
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
    if proof.get('verified') and proof.get('viewportCoverage') != 'measured':
        raise ValueError('纸面防撞缺少实际视口可见性证据')
    if type(proof.get('verified')) is not bool or not isinstance(proof.get('collisions'), list):
        raise ValueError('纸面防撞回执缺少结论或碰撞记录')
    if proof['verified'] != (not proof['collisions']):
        raise ValueError('纸面防撞回执结论与碰撞记录不一致')
    return proof
