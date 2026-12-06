"""Keep plan drawing and standalone linework conversion in separate jobs."""
import json
import os
from pathlib import Path


def activate_plan_process():
    # Set only in a plan worker. CAD helpers and other descendants inherit it.
    os.environ['CODEX_PLAN_SKILL_ACTIVE'] = '1'


def require_plan_inputs(*paths):
    """Reject identifiable linework jobs and exports before resuming or writing."""
    checked = set()
    for value in filter(None, paths):
        path = Path(value).resolve()
        for parent in ((path, *path.parents) if path.is_dir() else path.parents):
            if parent in checked:
                break
            checked.add(parent)
            if (parent.name.casefold() == 'tasks' and
                    parent.parent.name.casefold() == 'tianzhenlineworkportable'):
                raise ValueError(f'平面自动化禁止续用线稿转天正作业，请使用本项目原始资料：{path}')
            for name in ('处理状态.json', 'task.json'):
                receipt = parent / name
                if not receipt.is_file():
                    continue
                try:
                    data = json.loads(receipt.read_text(encoding='utf-8-sig'))
                except (UnicodeError, json.JSONDecodeError):
                    continue
                if (isinstance(data, dict) and isinstance(data.get('root'), str) and data.get('schema') == 1 and
                        {'sourceCopy', 'root', 'sourceSha256', 't9Verified', 'output'} <= data.keys() and
                        (name == '处理状态.json' or Path(data['root']).resolve() == parent)):
                    raise ValueError(f'平面自动化禁止续用线稿转天正作业，请使用本项目原始资料：{path}')

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('inputs', nargs='*', type=Path)
    args = parser.parse_args()
    activate_plan_process()
    require_plan_inputs(args.source, *args.inputs)
