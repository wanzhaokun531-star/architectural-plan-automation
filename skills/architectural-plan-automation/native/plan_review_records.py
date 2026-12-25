"""Validate existing readbacks, historical generation receipts and inherited issue ledgers."""
import csv
import io
from pathlib import Path

from plan_runtime_identity import digest, read


def rule_attention(record):
    """Carry measured locations into the final attention list, without granting repair permission."""
    attention = []
    for key, row in record['records'].items():
        if row['status'] not in ('pending','failed'):
            continue
        objects = list(row.get('reviewObjects') or [])
        terminal = row.get('terminalCheck') or {}
        if not objects and key=='NC07' and row['status']=='pending':
            for event in row.get('events',[]):
                if event.get('check')!='collinear-source-pairs':
                    continue
                for pair in event['measurement'].get('pairs',[]):
                    if pair.get('bothVisible') and len(pair.get('paths') or [])==2:
                        objects.append(' ↔ '.join(pair['paths']))
        if not objects and row.get('executionScope')=='storey-readback':
            # Shared storey evidence may include a secondary stair with no native handle.
            # Do not attribute its problem to the main stair on the same floor.
            objects = list(dict.fromkeys(str(f)+'层（共用楼梯核查范围）'
                                         for f in terminal.get('affected',[]) if f is not None))
        attention.append(dict(rule=key,status=row['status'],reason=row['reason'],
                              objects=objects,
                              evidence='rule-observations.json#/records/'+key))
    return attention


def _matches_expected_walls(data, expected_walls, current_hash):
    if (
        not isinstance(data, dict)
        or data.get("contract") != "plan.final-wall-heights.v2"
        or data.get("expected") != expected_walls
        or data.get("savedReopened") is not True
        or data.get("verified") is not True
        or data.get("outputSHA256") != current_hash
        or data.get("unresolved") != []
    ):
        return False
    from wall_height_pipeline import _readable, _same_measurement, wall_height_target
    protected_keys = {'base', 'left', 'right', 'start', 'end'}
    expected_map = {}
    for floor in expected_walls.get("floors", []):
        for wall in floor.get("walls", []):
            if type(wall.get("nativeLowWall")) is not bool or not all(_readable(k, wall.get(k)) for k in protected_keys):
                return False
            target, target_basis = wall_height_target(floor, wall)
            handle = str(wall.get("handle") or '').upper()
            if (not handle or handle in expected_map or floor.get("floor") in (None, '')
                or not _readable("height", target)):
                return False
            expected_map[handle] = (floor.get("component"), floor["floor"], target, target_basis, wall["nativeLowWall"])
    if not expected_map:
        return False
    actual_rows = data.get("walls", [])
    if len(actual_rows) != len(expected_map):
        return False
    actual_map = {}
    for row in actual_rows:
        if row.get("issue"):
            return False
        protection = row.get("protectedFields") or {}
        if set(protection) != protected_keys or any(value != "verified" for value in protection.values()):
            return False
        key = str(row.get("object") or '').upper()
        if key in actual_map or key not in expected_map:
            return False
        panel, floor_number, exp_height, target_basis, exp_low = expected_map[key]
        if (
            (row.get("panel"), row.get("floor")) != (panel, floor_number)
            or (target_basis == 'frozen-per-wall' and row.get('heightBasis') != target_basis)
            or row.get("nativeLowWall") is not exp_low
            or not _same_measurement(row.get("actualHeight"), exp_height)
            or not _same_measurement(row.get("targetHeight"), exp_height)
        ):
            return False
        actual_map[key] = True
    if set(actual_map) != set(expected_map):
        return False
    recorded_excluded = data.get("expected", {}).get("excludedWalls", [])
    expected_excluded = expected_walls.get("excludedWalls", [])
    return recorded_excluded == expected_excluded


def reusable_wall_readback(current, basis, directory, initial):
    """Reuse an already reopened same-version wall readback only when drawing & expectations match 100%."""
    if current != initial or not basis.get("wallHeights") or not basis.get("sourceSHA256"):
        return None
    current_hash = digest(current)
    candidates = []
    sibling_gen = directory.parent / "generation"
    if sibling_gen.is_dir():
        candidates.extend(sorted(sibling_gen.rglob("storey-wall-height-readback.json"), key=lambda p: p.stat().st_mtime, reverse=True))
    if initial.parent.name == "publication" and (initial.parent.parent / "generation").is_dir():
        pub_gen = initial.parent.parent / "generation"
        if pub_gen != sibling_gen:
            candidates.extend(sorted(pub_gen.rglob("storey-wall-height-readback.json"), key=lambda p: p.stat().st_mtime, reverse=True))
    adjacent = initial.parent / "storey-wall-height-readback.json"
    if adjacent.is_file():
        candidates.append(adjacent)
    for path in candidates:
        try:
            data = read(path)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("sourceSHA256") == basis["sourceSHA256"] and _matches_expected_walls(data, basis["wallHeights"], current_hash):
            return path
    return None


def historical_generation(source, lock_path, lock_sha, drawing, basis_path):
    if not lock_path:
        return False
    from plan_runtime_identity import compare, release_for, route_machine, verify
    lock = read(lock_path)
    if lock.get('mode') != 'generate' or lock.get('entry') == lock.get('selected'):
        return False
    if not lock_sha or lock_sha != digest(lock_path):
        raise ValueError('历史复现缺少有效作业锁指纹')
    entry = Path(__file__).resolve().parents[1]
    selected, route = release_for(entry, source, 'generate')
    if (not route or Path(lock['entry']).resolve() != entry or selected == entry
            or lock.get('sourceSHA256') != digest(source)):
        raise ValueError('历史复现作业锁与当前原图或登记路线不符')
    registered = read(entry / 'assets/release-locks' / (digest(source) + '.json'))['files']
    machine = route_machine(selected, route, Path(lock['machine']), registered)
    if Path(lock['selected']).resolve() != machine.parent.parent.resolve():
        raise ValueError('历史复现选择的冻结副本与实际宿主不符')
    verified = verify(lock_path)
    compare(registered, verified['files'], '登记历史发行')
    compare(read(entry / 'assets/release-locks/default.json')['files'],
            verified['entryFiles'], '登记当前入口')
    job = Path(lock_path).resolve().parent
    staged = job / 'staged-candidate.json'
    if Path(drawing).resolve().parent != job / 'publication' or not staged.is_file():
        raise ValueError('历史复现须绑定本次已核宿主生成的暂存图及冻结复核依据')
    signatures = dict(lockSHA256=lock_sha, drawingSHA256=digest(drawing),
                      basisSHA256=digest(basis_path), loadsSHA256=digest(job / 'native-loads.json'))
    return historical_replay_scope(read(staged), signatures)


def historical_replay_scope(receipt, signatures):
    """Only old four-signature receipts use the historical, non-publishable audit scope."""
    if not isinstance(receipt, dict) or any(receipt.get(k) != v for k, v in signatures.items()):
        raise ValueError('历史暂存图、冻结依据、宿主或作业锁签名不符')
    metadata = set(receipt) - set(signatures)
    if not metadata:
        return True
    if (metadata != {'stage', 'independentFinalReviewPending'}
            or receipt['stage'] not in ('publish', 'candidate')
            or receipt['independentFinalReviewPending'] is not (receipt['stage'] == 'candidate')):
        raise ValueError('暂存回执阶段或待复核状态无效')
    # The generation itself is historical; a newly staged output takes the current full final-review path.
    return False


def inherited_ledgers(initial, current, directory):
    """Keep every original column and value while binding unresolved items to the reviewed DWG."""
    initial_hash, final_hash = digest(initial), digest(current)
    notes, products = [], []
    for path in sorted(initial.parent.glob("*遗留清单.csv")):
        named = path.name.startswith(initial.stem)
        try:
            contents = path.read_bytes()
        except OSError:
            if named:
                raise
            continue
        if not named and initial_hash.encode('ascii') not in contents:
            continue
        records = csv.reader(io.StringIO(contents.decode('utf-8-sig'), newline=''), strict=True)
        headers = next(records, [])
        rows = list(records)
        # Repeated revisions keep each prior binding. The newest appended binding owns the rows.
        bound = [i for i, value in enumerate(headers)
                 if value == '本次终版 DWG SHA-256' or value.startswith('本次终版 DWG SHA-256 #')]
        if bound:
            key = bound[-1]
        elif 'DWG SHA-256' in headers:
            key = headers.index('DWG SHA-256')
        elif named:
            raise ValueError('前序遗留项缺少 DWG 指纹列：' + path.name)
        else:
            continue
        if not named and not any(len(row) > key and row[key] == initial_hash for row in rows):
            continue
        for row in rows:
            if len(row) != len(headers) or row[key] != initial_hash:
                raise ValueError('前序遗留项与生成图不符：' + path.name)
            entry = dict(zip(headers, row))
            detail = [entry.get(k) for k in ('对象', '类别', '原因', '源图幅', '实际部位', '源对象', '问题')]
            prefix = "继承初版待核（返修后未重算关闭）　" if current != initial else "继承待核　"
            notes.append(prefix + ' / '.join(filter(None, detail)))
        product = path
        if current != initial:
            product = directory / f'{initial.stem}_继承{len(products)+1:02d}遗留清单.csv'
            additions = ['本次初版 DWG SHA-256', '本次终版 DWG SHA-256', '本次继承来源文件', '本次继承复核状态']
            suffix, number = '', 1
            while any(k + suffix in headers for k in additions):
                number += 1
                suffix = f' #{number}'
            with product.open('x', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(headers + [k + suffix for k in additions])
                for row in rows:
                    writer.writerow(row + [initial_hash, final_hash, path.name, '继承初版待核，返修后未重算'])
        products.append(dict(name=product.name, path=str(product), sha256=digest(product)))
    return notes, products
