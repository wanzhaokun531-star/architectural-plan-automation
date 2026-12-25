"""Generation host scheduling and ordered receipt checks without starting CAD."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/architectural-plan-automation/native'))
import source_plan_host as host
from plan_runtime_identity import _verify_owned_stages, digest, read, write_new


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'plan-test'
        self.folder.mkdir()
        self.source = self.root / 'input.dwg'
        self.source.write_bytes(b'root')
        self.plan = self.root / 'plan.json'
        self.spec = dict(captions=[dict(handle=str(i), newNumber=True, number='M') for i in range(36)])
        write_new(self.plan, self.spec)
        self.lock = self.root / 'release.json'
        self.binding = dict(inputs=dict(planSpec=dict(path=str(self.plan))), sourceSHA256=digest(self.source),
                            files={'tools/SourcePlan.dll': 'DLL', 'tools/SourcePlanLevel.arx': 'ARX'})
        write_new(self.lock, self.binding)
        write_new(self.root / 'release.json.generation.json',
                  dict(directory=str(self.folder), releaseSHA256=digest(self.lock)))
        self.enterContext(patch.dict(os.environ, PLAN_DRAW_RELEASE_LOCK=str(self.lock), PLAN_CAPTION_BATCH_SIZE=''))
        self.calls = []
        self.exit_error = None
        self.alter = False
        self.cad = self.enterContext(patch.object(host, 'SourcePlanSession')).return_value
        self.cad.nonce = 'unique'
        self.cad.session = self.root / 'session'
        self.cad.session.mkdir()
        owner = dict(session=str(self.cad.session), nonce=self.cad.nonce, processId=5)
        write_new(self.cad.session / 'isolation-host-receipt.json', owner)
        self.close = dict(owner, workerExited=True, workerExitCode=0, forcedTermination=False, timedOut=False,
                          inputDesktopChanged=False, workerForegroundEvents=0, workerUserDesktopShowEvents=0,
                          stillRunningOwnedWorker=False, nativeQuitConfirmed=True)
        self.cad.__exit__.side_effect = self.shutdown
        self.cad._execute_one.side_effect = self.execute

    def shutdown(self, *args):
        self.assertFalse(list(self.folder.rglob('owned-step.json')))
        if self.alter:
            self.source.write_bytes(b'changed')
        if self.exit_error:
            self.close.update(workerExitCode=-1073741819)
        write_new(self.cad.session / 'isolation-final.json', self.close)
        if self.exit_error:
            raise self.exit_error('shutdown')
        return False

    def execute(self, op, src, folder, extra):
        self.calls.append(op)
        folder.mkdir()
        (folder / 'candidate.dwg').write_bytes(src.read_bytes() + b'+')
        (folder / 'module-readback.sha256').write_text('DLL')
        resources={}
        (folder/'session.txt').write_text(str(self.cad.session))
        if op == 'captions':
            spec=extra[0][0] if isinstance(extra[0],tuple) else extra[0]
            resources['plan.json']=digest(spec)
            write_new(folder / 'renumbered.json', {r['handle']: r['number'] for r in read(spec)['captions']})
        write_new(folder / 'step.done.json', dict(id=op, ok=True))
        write_new(folder / 'receipt.json', dict(mode=op, session=str(self.cad.session),
                  source=str(src), sourceSHA256=digest(src), workerSHA256='DLL', levelWorkerSHA256='ARX',resourceSHA256=resources,
                  sessionStep=dict(index=len(self.calls), id=op), products={p.name: digest(p) for p in folder.iterdir()}))
        return folder / 'receipt.json'

    def generate(self):
        def steps(run):
            writer = self.folder / 'writer'
            run('write', self.source, writer, [self.plan])
            return run('captions', writer / 'candidate.dwg', self.folder / 'opening-numbers', [self.plan])
        return host.run_generation_sequence(None, self.folder, self.source, [self.plan], self.spec, steps)

    def verify(self):
        return _verify_owned_stages(self.lock, self.root, self.binding)

    def test_columns_continue_in_same_generation(self):
        self.spec['columnReplacements']=[dict(handle='C')]
        def stages(run):
            current=self.source
            for action,folder in [('write','writer'),('captions','opening-numbers'),('repair','native-columns')]:
                dest=self.folder/folder
                run(action,current,dest,[self.plan])
                current=dest/'candidate.dwg'
        host.run_generation_sequence(None,self.folder,self.source,[self.plan],self.spec,stages)
        self.assertEqual(self.calls,['write','captions','repair'])
        self.assertEqual(read(self.folder/'native-columns/owned-step.json')['sequenceLength'],3)
        self.cad.__enter__.assert_called_once()

    def test_two_batches_repair_share_one_host(self):
        self.spec['elevationTextMoves']=[dict(handle="A")]
        self.large()
        def stages(run):
            current=self.source
            for action,name in [('write','writer'),('captions','opening-numbers'),('repair','native-elevations')]:
                target=self.folder/name
                run(action,current,target,[self.plan])
                current=target/'candidate.dwg'
        host.run_generation_sequence(None,self.folder,self.source,[self.plan],self.spec,stages)
        self.cad.__enter__.assert_called_once()
        self.assertEqual(self.calls,['write','captions','captions','repair'])
        for i in (1,2):
            batch=self.folder/'opening-numbers'/('batch-'+str(i))
            self.assertEqual(len(read(batch/'renumbered.json')),23)
            self.assertEqual(read(batch/'owned-step.json')['sequenceLength'],4)

    def test_reject_swapped_batches_before_sealing(self):
        self.spec['columnReplacements']=[dict(handle='C')]
        self.large()
        def stages(run):
            run('write',self.source,self.folder/'writer',[self.plan])
            run('captions',self.folder/'writer/candidate.dwg',self.folder/'wrong',[self.plan])
        with self.assertRaisesRegex(ValueError,'连续生成步骤'):
            host.run_generation_sequence(None,self.folder,self.source,[self.plan],self.spec,stages)
        self.assertFalse(list(self.folder.rglob('owned-step.json')))


    def test_sequence_and_reordered_receipt(self):
        receipt = self.generate()
        self.assertEqual(self.calls, ['write', 'captions'])
        self.assertEqual(len(self.verify()), 2)
        rec = read(receipt)
        rec['sessionStep']['index'] = 1
        receipt.unlink()
        write_new(receipt, rec)
        marker = receipt.parent / 'owned-step.json'
        stamp = read(marker)
        marker.unlink()
        write_new(marker, dict(stamp, nativeReceiptSHA256=digest(receipt)))
        with self.assertRaisesRegex(ValueError, '序号'):
            self.verify()

    def large(self):
        self.spec['captions'] += [dict(handle=str(i),newNumber=True,number='M') for i in range(36,46)]
        self.plan.unlink()
        write_new(self.plan,self.spec)

    def independent(self,workspace,op,source,folder,extra,**options):
        self.assertTrue((self.folder/'writer/owned-step.json').exists())
        self.assertEqual(folder.name,'batch-2')
        f=self.root/'second'
        f.mkdir()
        self.cad.session=f
        owner=dict(session=str(f),nonce='another',processId=6)
        write_new(f/'isolation-host-receipt.json',owner)
        write_new(f/'isolation-final.json',dict(self.close,**owner))
        p=self.execute(op,source,folder,extra)
        r=read(p)
        r.pop('sessionStep')
        p.unlink()
        write_new(p,r)
        host._seal_step(self.cad,folder,1)
        return p

    def test_post_stair_sequence(self):
        self.spec['nativeFlights']=[dict(kind='TRStair')]*3
        self.large()
        def first(workspace,op,source,folder,extra,**kw):
            self.assertEqual(op,'write')
            old=self.cad.session
            self.cad.session=self.root/'standalone'
            self.cad.session.mkdir()
            owner=dict(session=str(self.cad.session),nonce='standalone',processId=7)
            write_new(self.cad.session/'isolation-host-receipt.json',owner)
            write_new(self.cad.session/'isolation-final.json',dict(self.close,**owner))
            path=self.execute(op,source,folder,extra)
            rec=read(path)
            del rec['sessionStep']
            path.unlink()
            write_new(path,rec)
            host._seal_step(self.cad,folder,1)
            self.calls.clear()
            self.cad.session=old
            return path
        def session(op,src,folder,extra):
            p=self.execute(op,src,folder,extra)
            step=folder/'step.done.json'
            step.unlink()
            write_new(step,dict(id=folder.name,ok=True))
            r=read(p)
            r['products'][step.name]=digest(step)
            r['sessionStep']['id']=folder.name
            p.unlink()
            write_new(p,r)
            return p
        def close(*args):
            self.assertEqual(len(list(self.folder.rglob('owned-step.json'))),1)
            write_new(self.cad.session/'isolation-final.json',self.close)
            return False
        self.cad.__exit__.side_effect=close
        self.cad._execute_one.side_effect=session
        with patch.object(host,'_run_owned_stage',side_effect=first):
            self.generate()
        self.assertEqual(self.calls,['captions','captions'])
        self.assertEqual(len(self.verify()),3)
        (self.folder/'opening-numbers'/'batch-2'/'step.done.json').write_text('{}')
        with self.assertRaises(ValueError):self.verify()

    def test_large_prefix_and_batch_tamper(self):
        self.large()
        with patch.object(host,'_run_owned_stage',side_effect=self.independent):
            self.generate()
        self.assertEqual(len(self.verify()),3)
        path=self.folder/'opening-numbers/plan-1.json'
        path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'分批门窗'):
            self.verify()

    def test_large_prefix_quit_restarts_from_root(self):
        self.large()
        self.exit_error=host._NativeShutdownAccessViolation
        with patch.object(host,'run_generation_step') as standalone:
            self.generate()
        self.assertEqual(standalone.call_args_list[0].args[2],self.source)
        self.assertFalse(list(self.folder.rglob('owned-step.json')))
        self.assertTrue((self.folder/'rejected-unique/opening-numbers/batch-1/receipt.json').exists())

    def test_no_mixed_receipts(self):
        receipt = self.generate()
        marker = receipt.parent / 'owned-step.json'
        stamp = read(marker)
        marker.unlink()
        write_new(marker, dict(stamp, sequenceLength=3))
        with self.assertRaisesRegex(ValueError, '连续生成'):
            self.verify()

    def test_shutdown_fault_restarts_original(self):
        self.exit_error = host._NativeShutdownAccessViolation
        with patch.object(host, 'run_generation_step') as standalone:
            self.generate()
        self.assertEqual(standalone.call_args_list[0].args[2], self.source)
        self.assertTrue((self.folder / 'rejected-unique/failure.json').is_file())
        self.assertFalse(list(self.folder.rglob('owned-step.json')))

    def test_changed_source_cannot_retry(self):
        self.alter = True
        self.exit_error = host._NativeShutdownAccessViolation
        with patch.object(host, 'run_generation_step') as standalone, self.assertRaisesRegex(ValueError, '原图'):
            self.generate()
        standalone.assert_not_called()

    def test_generic_failure_does_not_retry(self):
        self.exit_error = ValueError
        with patch.object(host, 'run_generation_step') as standalone, self.assertRaisesRegex(ValueError, 'shutdown'):
            self.generate()
        standalone.assert_not_called()
        self.assertFalse(list(self.folder.rglob('owned-step.json')))

    def test_explicit_batch_setting_keeps_old_route(self):
        with patch.dict(os.environ, PLAN_CAPTION_BATCH_SIZE='17'), patch.object(host, 'run_generation_step') as standalone:
            self.generate()
        self.assertEqual(standalone.call_count, 2)
        self.cad.__enter__.assert_not_called()
