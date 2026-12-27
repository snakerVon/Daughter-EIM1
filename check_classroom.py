"""Test the local confirmation dialog API with an isolated archive and a fake worker."""
import http.client
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import classroom
import check_school
import school


class Controller(unittest.TestCase):
    def setUp(self):
        check_school.Rehearsal.setUp(self)
        self.server=school.ThreadingHTTPServer((school.HOST,0),classroom.WebSchool)
        self.server.address=f'{school.HOST}:{self.server.server_port}'
        self.server.desk=classroom.Desk()
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.release=threading.Event()
        self.finished=threading.Event()
        self.addCleanup(self.release.set)
        payload=b'<html>test fixture only</html>'
        def fake(*args):
            self.release.wait(5)
            return payload,{'candidate_sha256':school.digest(payload),'before_nll':2,'after_nll':1,'examples':[]}
        self.compute=self.enterContext(patch.object(school.engine,'execute',side_effect=fake))
        desk=self.server.desk
        finish=desk.finish
        def signal(*args):
            finish(*args)
            self.finished.set()
        desk.finish=signal
        p=school.record('plan',self.plan)
        self.pair={'ref':p['id'],'hash':p['fingerprint']}
        self.assertEqual(self.post('prepare',self.pair,400).keys(),{'error'})
        school.record('review',dict(**self.pair,decision='ready'))

    def post(self,path,body,status=200,origin=None):
        c=http.client.HTTPConnection(self.server.address,timeout=5)
        try:
            c.request('POST','/'+path,json.dumps(body),{'Origin':origin or 'http://'+self.server.address,'Content-Type':'application/json'})
            reply=c.getresponse();data=json.loads(reply.read())
            self.assertEqual(reply.status,status,data)
            return data
        finally:
            c.close()

    def ticket(self):
        return {**self.pair,**self.post('prepare',self.pair)}

    def test_abort_and_revalidate(self):
        self.post('prepare',self.pair,403,origin='http://example.org')
        t=self.ticket();self.post('cancel',t)
        self.post('start',dict(**t,approved=True),400)
        self.post('start',self.ticket(),400)
        self.post('start',{**self.ticket(),'approved':True,'hash':'0'*64},400)
        t=self.ticket();school.ORIGINAL.write_bytes(b'changed fixture')
        self.post('start',dict(**t,approved=True),400)
        self.assertEqual(school.state()['runs'],[])
        self.compute.assert_not_called()

    def test_stop_once(self):
        t=dict(**self.ticket(),approved=True)
        self.post('start',t);self.post('start',t,400)
        self.post('stop',self.pair);self.assertTrue(self.server.desk.snapshot()['active']['stopping'])
        self.release.set();self.assertTrue(self.finished.wait(4))
        self.assertEqual(school.state()['runs'][0]['status'],'stopped')
        self.post('prepare',self.pair,400)
        self.assertEqual(self.compute.call_count,1)

    def test_candidate(self):
        t=dict(**self.ticket(),approved=True);other=dict(**self.ticket(),approved=True)
        self.post('start',t);self.post('start',other,400)
        self.release.set();self.assertTrue(self.finished.wait(4))
        state=self.server.desk.snapshot()
        self.assertEqual(state['runs'][0]['status'],'candidate');self.assertIsNone(state['active'])
        self.assertEqual(self.compute.call_count,1)
        self.assertTrue(state['original'] and state['backup'])


if __name__=='__main__':
    unittest.main()
