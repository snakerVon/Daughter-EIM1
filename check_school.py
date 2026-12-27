"""Isolated rehearsal; never write to the actual classroom or sampler."""
from pathlib import Path
import sys
import shutil
import tempfile
import unittest
import json
import subprocess
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import school
import engine
import numpy as np


class Rehearsal(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        for name in ('step400.html','baseline.json'):
            shutil.copyfile(school.HOME/name,root/name)
        shutil.copyfile(school.ORIGINAL,root/'index.html')
        context=patch.multiple(school,HOME=root,ORIGINAL=root/'index.html')
        context.start()
        self.addCleanup(context.stop)
        self.plan={k:'测试文本' for k in school.FIELDS}
        self.plan.update(text='天上月。',params=json.dumps(engine.DEFAULT))

    def test_recovery(self):
        dest=school.HOME/'restored.html'
        school.recover(dest)
        self.assertEqual(dest.read_bytes(),school.ORIGINAL.read_bytes())
        self.assertRaises(FileExistsError,school.recover,dest)
        (school.HOME/'step400.html').write_bytes(b'bad')
        self.assertRaises(ValueError,school.recover,school.HOME/'bad.html')
        self.assertRaises(ValueError,school.record,'plan',self.plan)

    def test_preflight(self):
        self.assertRaises(ValueError,school.record,'plan',{'title':'缺少教材'})
        first=school.record('plan',self.plan)
        request={'ref':first['id'],'decision':'ready','hash':first['fingerprint']}
        next_plan=school.record('plan',{**self.plan,'text':'天上星。'})
        self.assertRaises(ValueError,school.record,'review',{**request,'hash':next_plan['fingerprint']})
        school.record('review',request)
        self.assertRaises(ValueError,school.record,'review',request)
        self.assertRaises(ValueError,school.record,'train',request)
        school.record('note',{'text':'观察'})
        self.assertEqual(len(school.state()['rows']),4)
        school.ORIGINAL.write_bytes(b'bad')
        self.assertRaises(ValueError,school.record,'review',{'ref':next_plan['id'],'hash':next_plan['fingerprint'],'decision':'ready'})
        self.assertRaises(ValueError,school.record,'plan',self.plan)

    def test_corpus_and_limits(self):
        for text in ['今夜的月','XYZ','＊月','月'*8193]:
            self.assertRaises(ValueError,school.record,'plan',{**self.plan,'text':text})
        for invalid in [{'batch':True},{'lr':float('nan')},{'steps':201},{'seed':-1},{'eval':'x'}]:
            cfg=json.dumps({**engine.DEFAULT,**invalid})
            self.assertRaises(ValueError,school.record,'plan',{**self.plan,'params':cfg})

    def test_gate_no_execution(self):
        plan=school.record('plan',self.plan)
        ref,fp=plan['id'],plan['fingerprint']
        with patch.object(engine,'execute',side_effect=AssertionError('must not run')) as compute:
            self.assertRaises(ValueError,school.run_once,ref,fp)
            school.record('review',dict(ref=ref,hash=fp,decision='ready'))
            self.assertRaises(ValueError,school.run_once,ref,'0'*64)
            with patch('sys.stdin.isatty',return_value=False):
                self.assertRaises(ValueError,school.run_once,ref,fp)
            with patch.object(engine,'identity',return_value='changed'):
                self.assertRaises(ValueError,school.run_once,ref,fp)
            with patch.object(school,'confirm',side_effect=lambda *args: school.ORIGINAL.write_bytes(b'changed')):
                self.assertRaises(ValueError,school.run_once,ref,fp)
            compute.assert_not_called()
        self.assertEqual(school.state()['runs'],[])

    def test_spent_on_failure_mock_only(self):
        p=school.record('plan',self.plan)
        ref,fp=p['id'],p['fingerprint']
        school.record('review',dict(ref=ref,hash=fp,decision='ready'))
        with redirect_stdout(StringIO()), patch.object(school,'confirm'), patch.object(engine,'execute',side_effect=ValueError('mock interruption')) as fake:
            self.assertRaisesRegex(ValueError,'mock interruption',school.run_once,ref,fp)
            self.assertRaisesRegex(ValueError,'已经使用',school.run_once,ref,fp)
            self.assertEqual(fake.call_count,1)
        self.assertEqual(school.state()['runs'][0]['status'],'stopped')
        self.assertFalse((school.HOME/'runs'/str(ref)/'candidate.html').exists())

    def test_mock_candidate_is_separate(self):
        p=school.record('plan',self.plan)
        ref,fp=p['id'],p['fingerprint']
        school.record('review',dict(ref=ref,hash=fp,decision='ready'))
        payload=b'<html>isolated fixture only</html>'
        report={'candidate_sha256':engine.sha(payload),'steps':[]}
        with redirect_stdout(StringIO()),patch.object(school,'confirm'),patch.object(engine,'execute',return_value=(payload,report)):
            school.run_once(ref,fp)
            self.assertRaises(ValueError,school.run_once,ref,fp)
        folder=school.HOME/'runs'/str(ref)
        self.assertEqual((folder/'candidate.html').read_bytes(),payload)
        self.assertEqual(json.loads((folder/'report.json').read_bytes()),report)
        self.assertEqual(engine.sha((folder/'plan.json').read_bytes()),fp)
        self.assertTrue(school.checked(school.ORIGINAL))
        self.assertEqual(school.state()['runs'][0]['status'],'candidate')

    def test_read_only_parity(self):
        d=engine.Decoder(school.ORIGINAL.read_bytes())
        ids=np.array([d.page.index(c) for c in '~我是不是我？'])
        h,b,c=d.features(ids)
        logits=h@(d.w['output.word']+d.meanings)+b
        joint=engine.softmax(np.column_stack([logits,c]))[-1]
        p=joint[:384].copy();np.add.at(p,ids,joint[384:])
        ref=json.loads(subprocess.check_output([engine.node(),str(engine.ROOT/'baseline.cjs'),'--check']))
        np.testing.assert_allclose(np.log(p),ref,atol=1e-6,rtol=0)
        self.assertEqual(engine.sample(d.raw),school.state()['baseline'])
        self.assertEqual(engine.unpack(d.export(d.w['output.word']))[2],d.raw)

    def test_synthetic_math(self):
        # Two arbitrary 2-D vectors and three classes; no model data.
        x=np.array([[1.,.2],[.7,-.1]])
        w=np.zeros((2,3)); b=np.zeros((2,3)); copy=np.array([[0.,-np.inf],[0.,.3]])
        chunk=(x,b,copy,np.array([0,0]),np.array([0,2]))
        loss,g=engine.objective(*chunk,w)
        for i in range(w.size):
            delta=np.zeros_like(w);delta.flat[i]=1e-6
            approx=(engine.objective(*chunk,w+delta)[0]-engine.objective(*chunk,w-delta)[0])/2e-6
            self.assertAlmostEqual(g.flat[i],approx,places=7)
        candidate,_=engine.optimize(w,w,[chunk],engine.DEFAULT,lambda:None)
        self.assertLess(engine.objective(*chunk,candidate)[0],loss)
        self.assertFalse(w.any())


if __name__=='__main__':
    unittest.main()
