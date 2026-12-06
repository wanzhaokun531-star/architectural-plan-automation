import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from plan_runtime_identity import _verify_owned_stages, bind_generation_directory, digest, read, write_new
from source_plan_host import _verify_source_plan_isolation, run_generation_step


class OwnedGenerationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root/'original.dwg'
        self.src.write_bytes(b'original')
        self.spec = self.root/'plan.json'
        write_new(self.spec, {'captions': [dict(handle=str(i), newNumber=True) for i in range(19)]})
        self.binding = dict(sourceSHA256=digest(self.src), inputs={'planSpec': {'path': str(self.spec)}},
                            files={'tools/SourcePlan.dll': 'A'*64, 'tools/SourcePlanLevel.arx': 'B'*64})
        self.lock = self.root/'lock.json'
        write_new(self.lock, self.binding)
        self.shared = self.root/'work'
        self.work = self.shared/'plan-123456abcd'
        self.work.mkdir(parents=True)
        bind_generation_directory(self.lock, self.work)
        self.outcomes = []
        self.inputs = []
        self.active = False
        owner = self

        class CAD:
            def __init__(self, _ws):
                self.nonce = str(len(owner.inputs)+1)
                self.session = owner.root / ('host-'+self.nonce)

            def __enter__(self):
                owner.assertFalse(owner.active)
                owner.active = True
                self.session.mkdir()
                self.identity = dict(nonce=self.nonce, processId=int(self.nonce), session=str(self.session))
                write_new(self.session/'isolation-host-receipt.json', self.identity)
                return self

            def _execute_one(self, op, src, target, extra):
                owner.inputs.append(digest(src))
                target.mkdir()
                (target/'candidate.dwg').write_bytes(Path(src).read_bytes()+self.nonce.encode())
                (target/'module-readback.sha256').write_text('A'*64)
                (target/'session.txt').write_text(str(self.session))
                products = {'candidate.dwg': digest(target/'candidate.dwg')}
                if op=='captions':
                    captions = read(extra[0][0])['captions']
                    write_new(target/'renumbered.json', {x['handle']: 'M' for x in captions})
                    products['renumbered.json'] = digest(target/'renumbered.json')
                write_new(target/'receipt.json', dict(mode=op, source=str(src), sourceSHA256=digest(src),
                    session=str(self.session), products=products, workerSHA256='A'*64, levelWorkerSHA256='B'*64))

            def __exit__(self, exc_type, exc, tb):
                owner.active = False
                (self.session/'done').write_text('OK')
                (self.session/'quit').mkdir()
                write_new(self.session/'quit/step.done.json', {'ok': True})
                code = owner.outcomes.pop(0) if owner.outcomes else 0
                write_new(self.session/'isolation-final.json', dict(**self.identity, workerExited=True,
                    workerExitCode=code, forcedTermination=False, timedOut=False, inputDesktopChanged=False,
                    workerForegroundEvents=0, workerUserDesktopShowEvents=0, stillRunningOwnedWorker=False))
                if exc_type is None:
                    _verify_source_plan_isolation(self.session)

        for mock in (patch('source_plan_host.SourcePlanSession', CAD),
                     patch.dict(os.environ, {'PLAN_DRAW_RELEASE_LOCK':str(self.lock)})):
            mock.start()
            self.addCleanup(mock.stop)

    def run_pipeline(self):
        writer = self.work/'writer'
        run_generation_step(self.root, 'write', self.src, writer)
        run_generation_step(self.root, 'captions', writer/'candidate.dwg', self.work/'numbers',
                            [(self.spec,'plan.json')])
        return _verify_owned_stages(self.lock, self.shared, self.binding)

    def test_fresh_host_per_batch_and_retry_only_from_accepted_input(self):
        self.outcomes = [0, 0xc0000005, 0, 0]
        accepted = self.run_pipeline()
        self.assertEqual(len(accepted),3)
        self.assertEqual(self.inputs[1],self.inputs[2])
        self.assertEqual([r['source'] for r in accepted], [self.inputs[i] for i in (0,2,3)])
        self.assertEqual(accepted[-1]['output'], digest(self.work/'numbers/candidate.dwg'))
        self.assertEqual(len(list(self.work.rglob('*-rejected-*.json'))),1)

    def test_second_shutdown_fault_keeps_final_output_absent(self):
        self.outcomes=[0xc0000005, 0xc0000005]
        with self.assertRaisesRegex(ValueError,'访问冲突'):
            self.run_pipeline()
        self.assertFalse((self.work/'writer').exists())
        self.assertEqual(len(list(self.work.glob('*-rejected-*.json'))),2)

    def test_other_exit_is_never_retried(self):
        self.outcomes=[70,0]
        with self.assertRaisesRegex(ValueError,'未正常退出'):
            self.run_pipeline()
        self.assertEqual(len(self.inputs),1)
        self.assertFalse((self.work/'writer').exists())

    def test_gate_checks_each_batch_and_refuses_missing_or_tampered_closure(self):
        self.run_pipeline()
        folder=self.work/'numbers/batch-1'
        proof=read(folder/'owned-step.json')
        (folder/'owned-step.json').unlink()
        with self.assertRaisesRegex(ValueError,'未形成完整'):
            _verify_owned_stages(self.lock, self.shared, self.binding)
        write_new(folder/'owned-step.json',proof)
        close=read(folder/'isolation-final.json')
        close['workerExitCode']=0xc0000005
        (folder/'isolation-final.json').write_text(json.dumps(close))
        with self.assertRaisesRegex(ValueError,'回执指纹'):
            _verify_owned_stages(self.lock, self.shared, self.binding)

    def test_concurrent_shared_workdirs_only_read_lock_bound_generation(self):
        other = self.shared/'plan-2222222222'
        other.mkdir()
        (other/'owned-step.json').write_text('{')
        self.assertEqual(len(self.run_pipeline()), 3)
        with self.assertRaisesRegex(ValueError,'生成工作目录'):
            _verify_owned_stages(self.lock, other, self.binding)
