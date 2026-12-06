import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from plan_skill_scope import activate_plan_process, require_plan_inputs


class PlanSkillScopeTests(unittest.TestCase):
    def test_plan_worker_sets_its_local_scope(self):
        with patch.dict(os.environ, clear=False):
            activate_plan_process()
            self.assertEqual(os.environ['CODEX_PLAN_SKILL_ACTIVE'], '1')

    def test_original_allowed_but_linework_job_and_export_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            job = base / 'TianzhenLineworkPortable' / 'tasks' / 'skill-test'
            export = base / 'conversion'
            job.mkdir(parents=True)
            export.mkdir()
            receipt = dict(schema=1, root=str(job), output=str(export),
                           sourceSha256='a'*64, sourceCopy=str(job/'source.dwg'), t9Verified=False)
            (export/'处理状态.json').write_text(json.dumps(receipt), encoding='utf-8')
            (base/'task.json').write_text('{"schema": 1}', encoding='utf-8')
            require_plan_inputs(base/'originalT9.dwg')
            for foreign in (job/'selection.dwg', export/'subdir'/'drawing.dwg'):
                with self.subTest(foreign=foreign), self.assertRaisesRegex(ValueError, '线稿转天正'):
                    require_plan_inputs(base/'originalT9.dwg', foreign)

