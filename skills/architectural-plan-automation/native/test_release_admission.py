import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import plan_runtime_identity as identity
import runtime_preflight as preflight


class ReleaseAdmissionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / 'skill'
        self.legacy = self.base / 'legacy'
        self.source = self.base / 'input.dwg'
        self.source.write_bytes(b'test source')
        self.source_sha = identity.digest(self.source)
        self.machine = self.base / 'machine.json'
        self.machine.write_text('{}')
        roles = {'SKILL.md', 'native/owned_plan_host.py', 'native/plan_skill_scope.py',
                 'tools/SourcePlanLevel.arx', 'tools/PlanDrawingReview.dll', 'tools/SourcePlan.dll',
                 'assets/annotation-template/standard.json'}
        for name, mode in preflight.UNIFIED_MODES.items():
            roles.add(mode['entry'].split()[0])
            roles.update(preflight.MODE_FILES[name])
        for name in sorted(roles):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        shutil.copytree(self.root, self.legacy)
        self.route = dict(runtime=str(self.legacy),
                          entrySHA256=identity.digest(self.legacy / 'tools/Invoke-PlanDraw.ps1'))
        self.write('assets/local-generation-routes.json', {'projects': {self.source_sha: self.route}})
        self.profile = self.write('assets/release-locks/' + self.source_sha + '.json',
                                  {'files': identity.release_files(self.legacy)})
        self.default = self.write('assets/release-locks/default.json', {'files': identity.release_files(self.root)})

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
        return path

    def begin(self, routed):
        record = self.base / ('routed.json' if routed else 'direct.json')
        with patch.object(identity, 'host_resources', return_value={}):
            result = identity.begin(self.root, self.source, 'generate', record, machine=self.machine, allow_route=routed)
        record.unlink()
        return result

    def test_direct_and_historical_require_valid_entry_registration(self):
        for routed in (False, True):
            self.assertEqual(self.begin(routed)['selected'], str(self.legacy if routed else self.root))
        valid = self.default.read_bytes()
        for invalid in (None, b'{}', b'{', b'{"files":{"invalid":"wrong"}}'):
            with self.subTest(invalid=invalid):
                self.default.unlink(missing_ok=True)
                if invalid is not None:
                    self.default.write_bytes(invalid)
                for routed in (False, True):
                    with self.assertRaises((ValueError, OSError)):
                        self.begin(routed)
                self.assertFalse((self.base / 'direct.json').exists())
                self.assertFalse((self.base / 'routed.json').exists())
        self.default.write_bytes(valid)
        self.profile.unlink()
        self.assertEqual(self.begin(False)['selected'], str(self.root))
        with self.assertRaisesRegex(ValueError, self.source_sha):
            self.begin(True)

    def test_route_with_changed_files_refuses_only_matching_generation(self):
        (self.legacy / 'tools/SourcePlan.dll').write_bytes(b'changed')
        details = preflight.inspect_project_routes(self.root, self.source)['sourceRoute']
        self.assertTrue(details['entryVerified'])
        self.assertEqual(details['admittedModes'], [])
        self.assertIn('SourcePlan.dll', details['error'])
        self.begin(False)
        with self.assertRaisesRegex(ValueError, 'SourcePlan.dll'):
            self.begin(True)

    def invoke(self, *arguments):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), patch.object(preflight, '__file__', str(self.root / 'native/runtime_preflight.py')), \
                patch.object(preflight, 'typography_contract', return_value={}):
            rc = preflight.main(arguments)
        return rc, json.loads(stdout.getvalue())

    def test_historical_host_override_secondary_files_and_direct_admission(self):
        kernel = self.base / 'vendor/kernels/test.arx'
        linetype = self.base / 'vendor/SYS/linetype.dbf'
        for file in (kernel, linetype):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b'fixture')
        config = dict(profile='test', profileRegistry='test', acadPath=str(self.source),
                      template=str(self.source), supportComponent=str(kernel), fonts={})
        for base in (self.root, self.legacy):
            host = base / 'host'
            host.mkdir(exist_ok=True)
            (host / 'machine.json').write_text(json.dumps(config), encoding='utf-8')
            for script in ('启动隔离桌面宿主.ps1', 'IsolatedCadHostNative.cs'):
                (host / 'controller' / script).write_bytes(b'fixture')
        workspace = self.base / 'override'
        shutil.copytree(self.root / 'host', workspace / 'host')
        project = self.base / 'project.tsv'
        dependency = self.base / 'schedule.tsv'
        dependency.write_bytes(b'schedule')
        project.write_text('FILE schedule "schedule.tsv"\n', encoding='utf-8')
        self.route['project'] = str(project)
        self.write('assets/local-generation-routes.json', {'projects': {self.source_sha: self.route}})
        self.write('assets/release-locks/' + self.source_sha + '.json', {'files': identity.release_files(self.legacy)})
        self.write('assets/release-locks/default.json', {'files': identity.release_files(self.root)})
        options = ('--source', str(self.source))
        self.assertTrue(self.invoke('--mode', 'generate', *options)[1]['ready'])

        (self.legacy / 'host/machine.json').unlink()
        self.assertEqual(self.invoke('--mode', 'generate', *options)[0], 2)
        listing = self.invoke('--list-modes', *options)[1]
        self.assertIn('machine.json', ' '.join(listing['modes']['generate']['missing']))
        self.assertTrue(listing['modes']['review']['admitted'])
        self.assertTrue(self.invoke('--mode', 'generate', *options, '--direct')[1]['ready'])
        self.assertEqual(self.invoke('--list-modes', *options, '--direct')[1]['generationRoute'], 'direct')
        override = ('--workspace-root', str(workspace))
        rc, admission = self.invoke('--mode', 'generate', *options, *override)
        self.assertEqual(rc, 0, admission)
        self.assertEqual(admission['runtime']['workerConfig'], str(workspace / 'host/machine.json'))

        dependency.unlink()
        rc, admission = self.invoke('--mode', 'generate', *options, *override)
        self.assertEqual(rc, 2)
        self.assertIn('schedule.tsv', ' '.join(admission['missing']))
        self.assertTrue(self.invoke('--list-modes', *options, *override, '--direct')[1]['modes']['generate']['admitted'])
        self.assertEqual(self.invoke('--mode', 'review', '--module-only', *options, *override)[0], 0)
        with self.assertRaisesRegex(FileNotFoundError, 'schedule.tsv'):
            identity.begin(self.root, self.source, 'generate', self.base / 'job.json', machine=workspace / 'host/machine.json')
        replacement = self.base / 'override-project.tsv'
        replacement.write_text('# explicit project has no secondary inputs\n', encoding='utf-8')
        receipt = identity.begin(self.root, self.source, 'generate', self.base / 'job.json',
                                 machine=workspace / 'host/machine.json', actual_inputs=[('project', replacement)])
        self.assertEqual(receipt['inputs']['project']['sha256'], identity.digest(replacement))
        self.assertNotIn('FILE schedule', receipt['inputs'])

    def test_mode_listing_and_single_preflight_agree_for_missing_components(self):
        checks = {
            'tools/Invoke-PlanDraw.ps1': preflight.BOUND_MODES | {'linework-inspect'},
            'native/p0_review.py': preflight.BOUND_MODES,
            'native/p1_room_review.py': preflight.BOUND_MODES,
            'native/p2_ac_review.py': preflight.BOUND_MODES,
            'native/plan_cad_mutex.py': preflight.BOUND_MODES | {'intake'},
            'assets/release-locks/default.json': preflight.BOUND_MODES,
        }
        for name, affected in checks.items():
            with self.subTest(name=name):
                path = self.root / name
                saved = path.read_bytes()
                path.unlink()
                try:
                    rc, listing = self.invoke('--list-modes')
                    self.assertEqual(rc, 0)
                    for mode, row in listing['modes'].items():
                        rc, detail = self.invoke('--mode', mode, '--module-only')
                        self.assertEqual(row['admitted'], mode not in affected, (name, mode, row))
                        self.assertEqual(detail['ready'], row['admitted'])
                        self.assertEqual(rc == 0, row['admitted'])
                        self.assertEqual(row['missing'], detail['missing'])
                        if mode in affected:
                            self.assertIn(Path(name).name, ' '.join(row['missing']))
                finally:
                    path.write_bytes(saved)
