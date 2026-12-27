"""Local-only shared notebook. The web UI and CLI use the same SQLite store."""
import argparse
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
from contextlib import closing
import webbrowser

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'private' / 'messages.sqlite3'
HOST = '127.0.0.1'
PORT = 18743
TYPES = {'note': '留言', 'handoff': '交接', 'idea': '提议', 'record': '记录'}


def connect():
    DB.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB, timeout=8)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def initialize():
    with closing(connect()) as conn, conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY, created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            role TEXT NOT NULL CHECK(role IN ('user','agent')), author TEXT NOT NULL,
            kind TEXT NOT NULL, body TEXT NOT NULL, reply INTEGER REFERENCES messages(id))''')


def read(after=0, limit=None):
    with closing(connect()) as conn:
        rows = conn.execute('SELECT * FROM messages WHERE id > ? ORDER BY id DESC LIMIT ?',
                            (after, limit if limit is not None else -1))
        return [dict(r) for r in rows]


def post(role, author, kind, body, reply=None):
    if not isinstance(author,str) or not 1 <= len(author.strip()) <= 40 or not author.isprintable():
        raise ValueError('署名应为 1 至 40 个可见字符')
    if not isinstance(body,str) or not 1 <= len(body.strip()) <= 6000 or '\0' in body:
        raise ValueError('请输入 1 至 6000 字的正文')
    if not isinstance(kind,str) or kind not in TYPES:
        raise ValueError('未知的留言类型')
    if reply is not None and (type(reply) is not int or not 0 < reply < 2**63):
        raise ValueError('回复编号无效')
    author.encode('utf8'); body.encode('utf8')
    with closing(connect()) as conn, conn:
        if reply is not None and not conn.execute('SELECT 1 FROM messages WHERE id=?',(reply,)).fetchone():
            raise ValueError('未找到要回复的留言')
        cur = conn.execute('INSERT INTO messages(role,author,kind,body,reply) VALUES(?,?,?,?,?)',
                           (role,author.strip(),kind,body.strip(),reply))
        return dict(conn.execute('SELECT * FROM messages WHERE id=?',(cur.lastrowid,)).fetchone())


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def answer(self, status, obj, mime='application/json'):
        data = obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return self.headers.get('Host') == f'{HOST}:{self.server.server_port}'

    def do_GET(self):
        if not self.allowed():
            return self.answer(403, {})
        files = {'/':('board.html','text/html'),'/board.css':('board.css','text/css'),
                 '/board.js':('board.js','text/javascript')}
        if self.path in files:
            path, mime = files[self.path]
            return self.answer(200,(ROOT/path).read_bytes(),mime)
        if self.path == '/health':
            return self.answer(200,{'app':'daughter-board-v1'})
        if self.path == '/messages':
            try:
                return self.answer(200,read())
            except sqlite3.Error:
                return self.answer(503,{'error':'暂时无法读取留言库'})
        self.answer(404,{})

    def do_POST(self):
        if (not self.allowed() or self.headers.get('Origin') != f'http://{HOST}:{self.server.server_port}'
                or self.headers.get_content_type() != 'application/json'):
            return self.answer(403, {})
        if self.path != '/messages':
            return self.answer(404, {})
        try:
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= 65536:
                raise ValueError('留言长度无效')
            data = json.loads(self.rfile.read(size).decode())
            if not isinstance(data,dict):
                raise ValueError('留言格式无效')
            msg = post('user',data.get('author'),data.get('kind'),data.get('body'),data.get('reply'))
        except (ValueError, RecursionError) as exc:
            return self.answer(400,{'error':str(exc)})
        except sqlite3.Error:
            return self.answer(503,{'error':'写入失败，请稍后重试'})
        self.answer(201,msg)


def serve(port, launch):
    url = f'http://{HOST}:{port}/'
    def open_page():
        if launch:
            if os.name == 'nt':
                os.startfile(url)
            else:
                webbrowser.open(url)
    try:
        server = ThreadingHTTPServer((HOST,port), Handler)
    except OSError:
        with closing(http.client.HTTPConnection(HOST,port,timeout=2)) as conn:
            conn.request('GET','/health')
            if json.loads(conn.getresponse().read(200)) != {'app':'daughter-board-v1'}:
                raise RuntimeError('端口被占用，请改用 serve --port 18744')
        print('留言板已启动：',url)
        open_page()
        return
    with server:
        print('花信 · 女儿留言板  ',url,'\n使用期间请保留此窗口，关闭窗口会停止服务，已发布留言不会丢失。',flush=True)
        open_page()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description='花信 · 女儿留言板')
    sub = parser.add_subparsers(dest='command',required=True)
    s = sub.add_parser('serve'); s.add_argument('--port',type=int,default=PORT); s.add_argument('--open',action='store_true')
    r = sub.add_parser('read'); r.add_argument('--after',type=int,default=0); r.add_argument('--limit',type=int)
    p = sub.add_parser('post'); p.add_argument('--author',required=True); p.add_argument('--kind',choices=TYPES,default='note')
    p.add_argument('--reply',type=int)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument('--text'); source.add_argument('--file',type=Path)
    args = parser.parse_args()
    initialize()
    if args.command == 'serve':
        serve(args.port,args.open)
    elif args.command == 'read':
        for msg in read(args.after,args.limit):
            print(json.dumps(msg,ensure_ascii=False))
    else:
        body = args.file.read_text(encoding='utf-8-sig') if args.file else args.text
        print(json.dumps(post('agent',args.author,args.kind,body,args.reply),ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError,OSError,sqlite3.Error,RuntimeError) as exc:
        sys.exit(f'操作失败：{exc}')
