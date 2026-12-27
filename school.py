"""Local review desk and a separate, interactive, single-use training command."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import secrets
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import engine
HOME = ROOT/'private'/'school'
ORIGINAL = ROOT/'index.html'
EXPECTED = 'c63d48945f63dbf77edc9207ca768ef8b41fa70145e2579eed18fc59fbc7ff2f'
WEIGHTS = 'c5eec640fe2d67322d0d941c1519bc04d019a273829678097e3fc5f20a696142'
SAMPLES = '67c77ec747508347a2cc595c71aa65cbe6158161c90419ff55998f65ef8604b9'
HOST = '127.0.0.1'
FIELDS = {'title':'课题','goal':'本轮目标','source':'来源与使用许可','text':'教材全文',
           'params':'执行参数 JSON（CPU · 仅更新 output.word）','cost':'时间、硬件和空间上限',
          'risks':'风险与停止条件','eval':'诗歌保留和哲学评测','rollback':'输出位置、备份与回退'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def checked(path):
    try:
        return digest(path.read_bytes()) == EXPECTED
    except OSError:
        return False


def write_new(path, data):
    with path.open('xb') as f:
        f.write(data)


def prepare():
    if not checked(ORIGINAL):
        raise ValueError('原版指纹不符，未建立档案')
    node = Path.home()/'.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe'
    samples = json.loads(subprocess.check_output([str(node) if node.exists() else 'node',str(ROOT/'baseline.cjs')]))
    if samples['weights'] != WEIGHTS or samples['sampler'] != EXPECTED:
        raise ValueError('样本基线异常')
    HOME.mkdir(exist_ok=True,parents=True)
    for name,data in [('step400.html',ORIGINAL.read_bytes()),('baseline.json',canonical(samples).encode())]:
        dest=HOME/name
        if not dest.exists():
            write_new(dest,data)
            dest.chmod(0o444)
        if dest.read_bytes()!=data:
            raise ValueError(f'{name} 与原始记录不符，拒绝覆盖')
    print('原版、备份、四条固定输出核对一致。')


def recover(dest):
    data=(HOME/'step400.html').read_bytes()
    if digest(data)!=EXPECTED or dest.suffix.lower()!='.html':
        raise ValueError('备份异常或目标不是 HTML')
    write_new(dest,data)
    if not checked(dest):
        raise ValueError('恢复校验失败')
    print('已恢复到新文件：',dest)


def connect():
    db=sqlite3.connect(HOME/'archive.sqlite3',timeout=5)
    db.row_factory=sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS journal(
      id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL,
      kind TEXT NOT NULL, contents TEXT NOT NULL, ref INTEGER, fingerprint TEXT NOT NULL)''')
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_review ON journal(ref) WHERE kind='review'")
    db.execute('''CREATE TABLE IF NOT EXISTS runs(
        plan INTEGER PRIMARY KEY REFERENCES journal(id), fingerprint TEXT NOT NULL,
        started TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL)''')
    return db


def record(kind, data):
    if not isinstance(data,dict):
        raise ValueError('格式错误')
    if kind in ('plan','review') and digest((HOME/'baseline.json').read_bytes())!=SAMPLES:
        raise ValueError('基线样本异常，暂停送审')
    with closing(connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        ref=None
        if kind=='plan':
            if set(data)!=set(FIELDS) or any(not isinstance(v,str) or not v.strip() for v in data.values()):
                raise ValueError('请完整填写方案，包括教材原文')
            if len(data['title'])>100:
                raise ValueError('课题不超过 100 字')
            if not checked(ORIGINAL) or not checked(HOME/'step400.html'):
                raise ValueError('原版或备份异常，已暂停送审')
            data={**data,'base':EXPECTED,'weights':WEIGHTS}
            data['binding']=engine.lock(ORIGINAL.read_bytes(),data,json.loads((HOME/'baseline.json').read_bytes()))
        elif kind=='note':
            if set(data)!={'text'} or not isinstance(data['text'],str) or not data['text'].strip():
                raise ValueError('请输入观察记录')
        elif kind=='review':
            ref=data.get('ref')
            if type(ref)!=int or not 0<ref<2**63 or data.get('decision') not in ('return','reject','ready'):
                raise ValueError('无效审阅')
            row=db.execute("SELECT * FROM journal WHERE id=? AND kind='plan'",(ref,)).fetchone()
            if not row or row['fingerprint']!=data.get('hash') or digest(row['contents'].encode())!=data['hash']:
                raise ValueError('方案指纹不符，请重新核对')
            if db.execute('SELECT 1 FROM journal WHERE ref=?',(ref,)).fetchone():
                raise ValueError('已经审阅，不可重复使用，请新建方案')
            if data['decision']=='ready' and not (checked(ORIGINAL) and checked(HOME/'step400.html')):
                raise ValueError('原版或备份异常，禁止通过预审')
            if data['decision']=='ready':
                validate_plan(json.loads(row['contents']))
            data={'hash':data['hash'],'decision':data['decision'],'reason':str(data.get('reason',''))}
        else:
            raise ValueError('没有此操作')
        encoded=canonical(data).encode()
        if len(encoded)>1500000:
            raise ValueError('本版仅支持 1.5 MB 以内的单次记录')
        fingerprint=digest(encoded)
        cur=db.execute('INSERT INTO journal(time,kind,contents,ref,fingerprint) VALUES(?,?,?,?,?)',
                       (datetime.now(timezone.utc).isoformat(),kind,encoded.decode(),ref,fingerprint))
        return {'id':cur.lastrowid,'fingerprint':fingerprint}


def state():
    samples=(HOME/'baseline.json').read_bytes()
    if digest(samples)!=SAMPLES:
        raise ValueError('基线样本校验失败')
    with closing(connect()) as db:
        rows=[]
        for item in db.execute('SELECT * FROM journal ORDER BY id DESC'):
            if digest(item['contents'].encode())!=item['fingerprint']:
                raise ValueError('记录校验失败，请停止审核并检查档案')
            rows.append({**dict(item),'contents':json.loads(item['contents'])})
        runs=[{**dict(r),'result':json.loads(r['result'])} for r in db.execute('SELECT * FROM runs ORDER BY started DESC')]
    return {'original':checked(ORIGINAL),'backup':checked(HOME/'step400.html'),
            'baseline':json.loads(samples),'rows':rows,'fields':FIELDS,'runs':runs,
            'engine':{'id':engine.LOADED,'version':engine.VERSION,'default':engine.DEFAULT,
                      'current':engine.LOADED==engine.identity()}}


def validate_plan(plan):
    original=ORIGINAL.read_bytes()
    samples=(HOME/'baseline.json').read_bytes()
    if (digest(original)!=EXPECTED or not checked(HOME/'step400.html') or digest(samples)!=SAMPLES
            or plan.get('base')!=EXPECTED or plan.get('weights')!=WEIGHTS):
        raise ValueError('原版、备份或对照组异常')
    baseline=json.loads(samples)
    if engine.lock(original,plan,baseline)!=plan.get('binding'):
        raise ValueError('训练引擎、运行环境、数据或配置改变，必须重新送审')
    return original,baseline


def pending(db,ref,fingerprint):
    if db.execute('SELECT 1 FROM runs WHERE plan=?',(ref,)).fetchone():
        raise ValueError('该方案的执行机会已经使用，禁止重试')
    row=db.execute("SELECT * FROM journal WHERE id=? AND kind='plan'",(ref,)).fetchone()
    review=db.execute("SELECT * FROM journal WHERE ref=? AND kind='review'",(ref,)).fetchone()
    if not row or not review:
        raise ValueError('缺少方案或预审记录')
    for item in [row,review]:
        if digest(item['contents'].encode())!=item['fingerprint']:
            raise ValueError('预审记录或方案损坏')
    decision=json.loads(review['contents'])
    if row['fingerprint']!=fingerprint or decision['hash']!=fingerprint or decision['decision']!='ready':
        raise ValueError('未通过预审或指纹不符')
    plan=json.loads(row['contents'])
    html,baseline=validate_plan(plan)
    return plan,html,baseline


def confirm(ref,fingerprint,plan):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError('只允许老爹本人在交互终端确认，拒绝管道和重定向')
    print(f'方案 #{ref} · {fingerprint}')
    for key,label in FIELDS.items():
        print(label,':',json.dumps(plan[key],ensure_ascii=False))
    print('锁定项：',canonical(plan['binding']))
    print('仅从 Step 400 开始；失败或中断同样消耗本次机会。尚未在当前对话批准请直接退出。')
    challenge=f'批准本次 #{ref} {fingerprint[:12]} {secrets.token_hex(3)}'
    started=time.monotonic()
    answer=input('请在 120 秒内亲自输入以下整行确认，其他输入取消：\n'+challenge+'\n> ')
    if answer!=challenge or time.monotonic()-started>120:
        raise ValueError('已取消或超时，未执行')


def run_once(ref,fingerprint):
    with closing(connect()) as db:
        plan,_,_=pending(db,ref,fingerprint)
    confirm(ref,fingerprint,plan)
    # Reload the exact snapshot under a write lock; commit before computing a single gradient.
    with closing(connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        plan,html,baseline=pending(db,ref,fingerprint)
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?)',
                   (ref,fingerprint,datetime.now(timezone.utc).isoformat(),'started','{}'))
    folder=HOME/'runs'/str(ref)
    try:
        folder.mkdir(parents=True,exist_ok=False)
        write_new(folder/'plan.json',canonical(plan).encode())
        print('已消耗单次授权。Ctrl+C 停止。候选目录：',folder,flush=True)
        candidate,report=engine.execute(html,plan,folder,baseline)
        validate_plan(plan)
        if (folder/'STOP').exists():
            raise ValueError('已手动停止')
        write_new(folder/'report.json',canonical(report).encode())
        write_new(folder/'candidate.html',candidate)
        if digest((folder/'candidate.html').read_bytes())!=report['candidate_sha256']:
            raise ValueError('候选版复核失败')
        with closing(connect()) as db, db:
            db.execute("UPDATE runs SET status='candidate',result=? WHERE plan=?",(canonical(report),ref))
    except BaseException as exc:
        with closing(connect()) as db, db:
            db.execute("UPDATE runs SET status='stopped',result=? WHERE plan=?",
                       (canonical({'reason':str(exc) or type(exc).__name__}),ref))
        raise
    print('候选版已另存，未替换原版。')


class Classroom(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def answer(self,status,data,mime='application/json'):
        raw=data if isinstance(data,bytes) else canonical(data).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get('Host')!=self.server.address:
            return self.answer(403,{})
        if self.path=='/health':
            return self.answer(200,{'app':'xiaoyu-school'})
        if self.path=='/state':
            try:
                return self.answer(200,state())
            except (OSError,sqlite3.Error,ValueError):
                return self.answer(500,{'error':'无法校验档案，请检查本机存储。'})
        files={'/':('school.html','text/html'),'/school.js':('school.js','text/javascript'),'/school.css':('school.css','text/css')}
        if self.path not in files:
            return self.answer(404,{})
        path,mime=files[self.path]
        self.answer(200,(ROOT/path).read_bytes(),mime)

    def do_POST(self):
        if (self.headers.get('Host')!=self.server.address or self.headers.get('Origin')!='http://'+self.server.address
                or self.headers.get_content_type()!='application/json'):
            return self.answer(403,{})
        if self.path not in ('/plan','/review','/note'):
            return self.answer(404,{})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=1500000:
                raise ValueError('请核对内容长度，上限 1.5 MB')
            result=record(self.path[1:],json.loads(self.rfile.read(n)))
        except (ValueError, RecursionError) as exc:
            return self.answer(400,{'error':str(exc)})
        except (OSError,sqlite3.Error):
            return self.answer(503,{'error':'保存失败，请刷新核对。'})
        self.answer(201,result)


def serve(port,launch):
    addr=f'{HOST}:{port}'
    url=f'http://{addr}/'
    try:
        server=ThreadingHTTPServer((HOST,port),Classroom)
    except OSError:
        with closing(http.client.HTTPConnection(HOST,port,timeout=3)) as conn:
            conn.request('GET','/health')
            if json.loads(conn.getresponse().read(128))!={'app':'xiaoyu-school'}:
                raise ValueError('端口已占用')
        if launch:
            os.startfile(url)
        return
    with server:
        server.address=addr
        print('小玉的小教室',url,' 保留本窗口以使用教室；关闭窗口不会丢失已保存记录。',flush=True)
        if launch:
            os.startfile(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('prepare'); sub.add_parser('read')
    sub.add_parser('recover').add_argument('target',type=Path)
    sub.add_parser('plan').add_argument('file',type=Path)
    run=sub.add_parser('run');run.add_argument('ref',type=int);run.add_argument('fingerprint')
    s=sub.add_parser('serve');s.add_argument('--port',type=int,default=18744);s.add_argument('--open',action='store_true')
    args=parser.parse_args()
    if args.action=='prepare': prepare()
    elif args.action=='recover': recover(args.target)
    elif args.action=='read': print(canonical(state()))
    elif args.action=='plan': print(canonical(record('plan',json.loads(args.file.read_text(encoding='utf-8-sig')))))
    elif args.action=='run': run_once(args.ref,args.fingerprint)
    else: serve(args.port,args.open)


if __name__=='__main__':
    try:
        main()
    except (OSError,sqlite3.Error,ValueError,subprocess.SubprocessError,EOFError,KeyboardInterrupt) as exc:
        sys.exit(f'操作失败：{exc}')
