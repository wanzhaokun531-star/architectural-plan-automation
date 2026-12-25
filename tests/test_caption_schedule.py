"""Exercise caption scheduling with no native host or user configuration."""
from pathlib import Path
from unittest.mock import patch
import os
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/architectural-plan-automation/native'))
import source_plan_host as host
from plan_runtime_identity import digest,read,write_new


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=self.root/'input.dwg'
        self.src.write_bytes(b'input')
        self.spec=self.root/'plan.json'
        self.out=self.root/'result'
        self.calls=[]
        self.failure=None
        self.alter=False

    def execute(self,op,source,folder,extra):
        spec=extra[0][0]
        rows=read(spec)['captions']
        self.calls.append((len(rows),digest(source)))
        if len(self.calls)==1 and self.failure:
            if self.alter:
                self.src.write_bytes(b'changed')
            raise self.failure('test')
        folder.mkdir()
        (folder/'candidate.dwg').write_bytes(Path(source).read_bytes()+b'+')
        (folder/'module-readback.sha256').write_text('A')
        (folder/'session.txt').write_text('s')
        numbers={r['handle']:r['number'] for r in rows}
        if self.alter:
            numbers[rows[0]['handle']]='unexpected'
        write_new(folder/'renumbered.json',numbers)
        write_new(folder/'receipt.json',dict(mode=op,session='s',sourceSHA256=digest(source),
            workerSHA256='A',levelWorkerSHA256='B',products={p.name:digest(p) for p in folder.iterdir()},
            resourceSHA256={'plan.json':digest(spec)}))
        return folder/'receipt.json'

    def test_project_schedule_is_frozen(self):
        self.process(46,override='30',captionBatchSize=16)
        self.assertEqual([c[0] for c in self.calls],[16,16,14])

    def test_project_limit_validation(self):
        for v in (None,False,4,'16',22.2,41):
            with self.assertRaises(ValueError):
                host.project_caption_batch_size(dict(captionBatchSize=v))
        self.assertIsNone(host.project_caption_batch_size({}))

    def process(self,total=36,override='',**options):
        items=[dict(handle=str(i),number='M'+str(i),newNumber=True) for i in range(total)]
        write_new(self.spec,dict(captions=items,**options))
        with patch.dict(os.environ,PLAN_CAPTION_BATCH_SIZE=override),patch.object(
                host,'_run_owned_stage',side_effect=lambda workspace,*args,**kw:self.execute(*args)):
            rec=read(host.run_generation_step(None,'captions',self.src,self.out,[(self.spec,'plan.json')]))
        self.assertEqual(read(self.out/'renumbered.json'),{r['handle']:r['number'] for r in items})
        return rec

    def test_complete_schedule(self):
        self.process()
        self.assertEqual(self.calls,[(36,digest(self.src))])

    def test_shutdown_only_regroups_from_original(self):
        self.failure=host._NativeShutdownAccessViolation
        rec=self.process()
        self.assertTrue(rec['regroupedAfterShutdown'])
        self.assertEqual([x[0] for x in self.calls],[36,17,17,2])
        self.assertEqual(self.calls[0][1],self.calls[1][1])
        self.assertEqual(self.calls[2][1],rec['batches'][0]['output'])

    def test_second_host_shutdown_does_not_repeat_accepted_rows(self):
        execute = self.execute
        def second_fault(*args):
            if len(self.calls)==1:
                self.calls.append((26,digest(args[1])))
                raise host._NativeShutdownAccessViolation('second host')
            return execute(*args)
        with patch.object(self,'execute',side_effect=second_fault):
            rec=self.process(52)
        self.assertEqual([x[0] for x in self.calls],[26,26,17,9])
        self.assertEqual(self.calls[2][1],rec['batches'][0]['output'])
        self.assertEqual(len(rec['batches']),3)

    def test_explicit_limit(self):
        self.process(36,'12')
        self.assertEqual([x[0] for x in self.calls],[12,12,12])

    def test_balanced_large_schedule(self):
        self.process(52)
        self.assertEqual([x[0] for x in self.calls],[26,26])

    def test_large_shutdown_repartitions_only_unaccepted_work(self):
        self.failure=host._NativeShutdownAccessViolation
        rec=self.process(52)
        self.assertTrue(rec['regroupedAfterShutdown'])
        self.assertEqual([x[0] for x in self.calls],[26,17,17,17,1])

    def test_limits_and_order(self):
        for size in (41,43,52,79,80,81,120,125):
            rows=list(range(size))
            chunks=host._caption_chunks(rows,40,True)
            self.assertEqual(sum(chunks,[]),rows)
            self.assertEqual(len(chunks),(size+39)//40)
            self.assertLessEqual(max(map(len,chunks)),40)
            self.assertLessEqual(len(chunks[0])-len(chunks[-1]),1)

    def test_business_failure_stops(self):
        self.failure=ValueError
        with self.assertRaisesRegex(ValueError,'test'):
            self.process()
        self.assertEqual(len(self.calls),1)

    def test_no_retry_with_changed_source(self):
        self.failure=host._NativeShutdownAccessViolation
        self.alter=True
        with self.assertRaisesRegex(ValueError,'输入已变化'):
            self.process()
        self.assertEqual(len(self.calls),1)

    def test_batch_wrong_number_stops(self):
        self.alter=True
        with self.assertRaisesRegex(ValueError,'实读编号'):
            self.process(36,'12')
        self.assertFalse((self.out/'receipt.json').exists())
