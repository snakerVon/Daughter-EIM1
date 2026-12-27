"""Browser confirmation and job control for the pinned Step 400 engine."""
from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import threading

sys.path.insert(0,str(Path(__file__).resolve().parent))
import school


class Desk:
    def __init__(self):
        self.lock=threading.Lock()
        self.tickets={}
        self.active=None

    def snapshot(self):
        with self.lock:
            data=school.state()
            data['webControl']=True
            data['active']=self.active
            return data

    def handle(self,action,body):
        if not isinstance(body,dict):
            raise ValueError('请求格式错误')
        ref,fp=body.get('ref'),body.get('hash')
        if type(ref)!=int or not 0<ref<2**63 or not isinstance(fp,str) or len(fp)!=64:
            raise ValueError('请刷新后核对编号和指纹')
        with self.lock:
            if action=='stop':
                if not self.active or (self.active['ref'],self.active['hash'])!=(ref,fp):
                    raise ValueError('当前没有这项训练，请刷新查看结果')
                (school.HOME/'runs'/str(ref)/'STOP').touch(exist_ok=True)
                self.active['stopping']=True
                return {'stopping':True}
            if action=='prepare':
                if self.active:
                    raise ValueError('请等待本次训练结束')
                with closing(school.connect()) as db:
                    school.pending(db,ref,fp)
                if len(self.tickets)>=32:
                    self.tickets.pop(next(iter(self.tickets)))
                ticket=secrets.token_urlsafe(32)
                self.tickets[ticket]=(ref,fp)
                return {'ticket':ticket}
            ticket=body.get('ticket')
            if not isinstance(ticket,str) or self.tickets.pop(ticket,None)!=(ref,fp):
                raise ValueError('确认窗口已失效，请刷新后重新核对')
            if action=='cancel':
                return {'cancelled':True}
            if action!='start' or body.get('approved') is not True or self.active:
                raise ValueError('缺少本人确认，或已有训练运行中')
            folder=school.HOME/'runs'/str(ref)
            with closing(school.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                plan,html,baseline=school.pending(db,ref,fp)
                if folder.exists():
                    raise ValueError('已有同名候选目录，未启动，请检查档案')
                started=datetime.now(timezone.utc).isoformat()
                db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',(ref,fp,started,'started','{}'))
            self.active={'ref':ref,'hash':fp,'stopping':False}
            self.tickets.clear()
            try:
                folder.mkdir(parents=True,exist_ok=False)
                school.write_new(folder/'plan.json',school.canonical(plan).encode())
                threading.Thread(target=self.work,args=(ref,folder,plan,html,baseline),daemon=False).start()
            except Exception as exc:
                self.finish(ref,'stopped',{'reason':str(exc)})
                raise ValueError('启动中断，已消耗本次机会，请检查记录') from exc
            return {'started':ref}

    def finish(self,ref,status,result):
        try:
            with closing(school.connect()) as db, db:
                db.execute("UPDATE runs SET status=?,result=? WHERE plan=? AND status='started'",
                           (status,school.canonical(result),ref))
        finally:
            self.active=None

    def work(self,ref,folder,plan,html,baseline):
        try:
            candidate,report=school.engine.execute(html,plan,folder,baseline)
            school.validate_plan(plan)
            with self.lock:
                if self.active['stopping'] or (folder/'STOP').exists():
                    raise ValueError('已手动停止')
                school.write_new(folder/'report.json',school.canonical(report).encode())
                school.write_new(folder/'candidate.html',candidate)
                if school.digest((folder/'candidate.html').read_bytes())!=report['candidate_sha256']:
                    raise ValueError('候选版复核失败')
                self.finish(ref,'candidate',report)
        except Exception as exc:
            with self.lock:
                self.finish(ref,'stopped',{'reason':str(exc) or type(exc).__name__})


class WebSchool(school.Classroom):
    def do_GET(self):
        if self.path!='/state' or self.headers.get('Host')!=self.server.address:
            return super().do_GET()
        try:
            data=self.server.desk.snapshot()
        except (OSError,sqlite3.Error,ValueError):
            return self.answer(500,{'error':'未能核对记录，请检查本机档案'})
        self.answer(200,data)

    def do_POST(self):
        if self.path not in ('/prepare','/cancel','/start','/stop'):
            return super().do_POST()
        if (self.headers.get('Host')!=self.server.address or self.headers.get('Origin')!='http://'+self.server.address
                or self.headers.get_content_type()!='application/json'):
            return self.answer(403,{})
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=4096:
                raise ValueError('请求长度错误')
            result=self.server.desk.handle(self.path[1:],json.loads(self.rfile.read(size)))
        except (ValueError,RecursionError) as exc:
            return self.answer(400,{'error':str(exc)})
        except (OSError,sqlite3.Error):
            return self.answer(503,{'error':'请刷新核对实际运行状态，不要重复启动'})
        self.answer(200,result)


def serve(port=18744,launch=False):
    addr=f'{school.HOST}:{port}'
    url=f'http://{addr}/#review'
    try:
        server=school.ThreadingHTTPServer((school.HOST,port),WebSchool)
    except OSError:
        with closing(http.client.HTTPConnection(school.HOST,port,timeout=3)) as conn:
            conn.request('GET','/health')
            if json.loads(conn.getresponse().read(128))!={'app':'xiaoyu-school'}:
                raise ValueError('教室端口被占用')
            conn.request('GET','/state')
            if not json.loads(conn.getresponse().read()).get('webControl'):
                raise ValueError('请先关闭旧版服务，再双击小玉的小教室')
        if launch:
            os.startfile(url)
        return
    with server:
        server.address=addr
        server.desk=Desk()
        print('小玉的小教室',url,' 使用期间请保留本窗口。',flush=True)
        if launch:
            os.startfile(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__=='__main__':
    serve(launch='--open' in sys.argv)
