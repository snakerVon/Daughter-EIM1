"""Frozen Step 400 decoder + small, deterministic next-character SGD head."""
import base64
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

os.environ['OPENBLAS_NUM_THREADS']='1'
os.environ['OMP_NUM_THREADS']='1'
import numpy as np

ROOT=Path(__file__).resolve().parent
NODE=Path.home()/'.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node.exe'
VERSION='玉芽 1.0 · CPU / output.word'
DEFAULT={'steps':5,'lr':0.001,'batch':2,'seed':42,'seconds':120}
LIMITS={'steps':(1,200),'lr':(1e-6,0.01),'batch':(1,8),'seed':(0,4294967295),'seconds':(10,600)}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity():
    files=['school.cmd','school.py','engine.py','baseline.cjs']
    return sha(json.dumps({name:sha((ROOT/name).read_bytes()) for name in files},sort_keys=True).encode())


LOADED=identity()


def node():
    path=str(NODE) if NODE.is_file() else shutil.which('node')
    if not path:
        raise ValueError('未找到 Node，无法复测原版')
    return path


def unpack(html):
    meta=json.loads(re.search(rb'const meta = (.*);',html)[1])
    packed=re.search(rb'''const packed = ["']([A-Za-z0-9+/=]+)["'];''',html)[1]
    return meta,packed,base64.b64decode(packed,validate=True)


def lock(html,plan,samples):
    if LOADED!=identity():
        raise ValueError('引擎文件已变更，请重启教室后重新送审')
    if sha(html)!=plan['base']:
        raise ValueError('原始模型指纹不符')
    meta,_,raw=unpack(html)
    if sha(raw)!=plan['weights']:
        raise ValueError('嵌入权重指纹不符')
    try:
        config=json.loads(plan['params'])
    except ValueError:
        raise ValueError('参数须使用教室提供的五项 JSON 配置') from None
    if not isinstance(config,dict) or set(config)!=set(LIMITS):
        raise ValueError('参数必须且只能包含 steps、lr、batch、seed、seconds')
    for key,(low,high) in LIMITS.items():
        v=config[key]
        if type(v) not in ((float,int) if key=='lr' else (int,)) or not low<=v<=high:
            raise ValueError(f'{key} 范围 {low} 至 {high}，除 lr 外只接受整数')
    text=plan['text']
    if not 2<=len(text)<=8192 or not text.strip('~ \n'):
        raise ValueError('教材须含有效正文，长度 2 至 8192 字符')
    unknown=sorted(set(text)-set(meta['page']))
    if unknown or '＊' in text:
        raise ValueError('教材含未收录字符或占位符，请人工改写：'+repr(unknown[:20]))
    for ex in samples['examples']:
        if ex['input'][1:] in text or ex['output'] in text:
            raise ValueError('固定试读题或原始输出只用于对照，不可作教材')
    node()
    return {'engine':LOADED,'version':VERSION,'numpy':np.__version__,'python':sys.version.split()[0],
            'text_sha256':sha(text.encode()),'characters':len(text),'config':config}


def softmax(x):
    z=np.exp(x-x.max(axis=1,keepdims=True))
    return z/z.sum(axis=1,keepdims=True)


def normalize(x):
    return x/np.sqrt((x*x).mean(axis=1,keepdims=True)+1e-6)


class Decoder:
    def __init__(self,html):
        meta,self.packed,self.raw=unpack(html)
        self.page=meta['page']
        self.html=html
        self.w={}
        offset=0
        for name,(rows,cols) in meta['weights']:
            if name=='output.word':
                self.start=offset
            self.w[name]=np.frombuffer(self.raw,'<f4',rows*cols,offset).reshape(rows,cols).astype('float64')
            offset+=rows*cols*4
        if offset!=len(self.raw):
            raise ValueError('权重长度错误')
        self.inputs=self.w['input.word']+self.w['input.meaning']@self.w['descriptors']
        self.meanings=self.w['output.meaning']@self.w['descriptors']

    def features(self,ids):
        n=len(ids)
        if not 1<=n<=128:
            raise ValueError('超出上下文')
        w=self.w
        def affinity(h,name,index):
            q=h@w[name+'.q'].T
            k=h@w[name+'.k'].T
            half=k.shape[1]//2
            k[1:,:half]=k[:-1,:half].copy()
            k[0,:half]=0
            score=(q@k.T)/math.sqrt(h.shape[1])+w[f'position.{index}'][:n,:n]
            score[np.triu_indices(n,1)]=-np.inf
            return score
        x=self.inputs[:,ids].T.copy()
        for i in range(2):
            layer=f'layers.{i}'
            h=normalize(x)
            for j in range(2):
                head=f'{layer}.heads.{j}'
                attention=softmax(affinity(h,head,j))
                x+=(attention@(h@w[head+'.v'].T))@w[head+'.o'].T
            x+=np.maximum(0,normalize(x)@w[layer+'.first'].T)@w[layer+'.second'].T
        h=normalize(x)
        return h,w['bias'][:n],affinity(h,'pointer',2)

    def export(self,word):
        block=word.astype('<f4').tobytes()
        raw=self.raw[:self.start]+block+self.raw[self.start+len(block):]
        html=self.html.replace(self.packed,base64.b64encode(raw),1)
        return html.replace('第 400 步'.encode(),'候选版 · 基于第 400 步'.encode(),1)


def objective(h,bias,copy,ids,y,output):
    """Marginalize all pointer paths to y. Only direct vocabulary logits vary."""
    logits=h@output+bias
    joint=softmax(np.column_stack([logits,copy]))
    direct=joint[:,:output.shape[1]]
    idx=np.arange(len(y))
    matched=direct[idx,y].copy()
    prob=matched+(joint[:,output.shape[1]:]*(ids[None,:]==y[:,None])).sum(axis=1)
    if not np.all(np.isfinite(prob)&(prob>0)):
        raise ValueError('目标概率异常，已停止')
    direct[idx,y]-=matched/prob
    return -np.log(prob).sum(),h.T@direct


def optimize(word,meanings,chunks,cfg,guard):
    rng=np.random.default_rng(cfg['seed'])
    word=word.copy()
    history=[]
    for step in range(cfg['steps']):
        guard()
        grad=np.zeros_like(word)
        loss=count=0
        for k in rng.choice(len(chunks),min(len(chunks),cfg['batch']),replace=False):
            h,b,c,ids,y=chunks[k]
            part,g=objective(h,b,c,ids,y,word+meanings)
            grad+=g;loss+=part;count+=len(y)
        grad/=count
        norm=float(np.linalg.norm(grad))
        if not np.isfinite(norm) or not np.isfinite(loss):
            raise ValueError('梯度或损失异常')
        word-=cfg['lr']*grad/max(1.,norm)
        history.append({'step':step+1,'batch_nll':loss/count,'norm':norm})
    return word.astype('<f4').astype('float64'),history


def sample(raw,timeout=30):
    # Only the pinned sampler code is executed; stdin contains numeric data only.
    result=subprocess.run([node(),str(ROOT/'baseline.cjs'),'--weights'],input=raw,
                          stdout=subprocess.PIPE,check=True,timeout=timeout)
    return json.loads(result.stdout)


def execute(html,plan,folder,baseline):
    cfg=plan['binding']['config']
    deadline=time.monotonic()+cfg['seconds']
    def guard():
        left=deadline-time.monotonic()
        if left<=0 or (folder/'STOP').exists():
            raise ValueError('已超时或收到停止请求')
        if shutil.disk_usage(folder).free<32*1024*1024:
            raise ValueError('可用空间低于 32 MiB')
        return left
    guard()
    decoder=Decoder(html)
    original=sample(decoder.raw,guard())
    if original!=baseline:
        raise ValueError('基线无法复现')
    tokens=np.array([decoder.page.index(c) for c in '~'+plan['text']])
    chunks=[]
    for pos in range(0,len(tokens)-1,128):
        guard()
        ids=tokens[:-1][pos:pos+128]
        y=tokens[pos+1:pos+1+len(ids)]
        chunks.append((*decoder.features(ids),ids,y))
    def score(word):
        total=0
        for h,b,c,ids,y in chunks:
            guard()
            total+=objective(h,b,c,ids,y,word+decoder.meanings)[0]
        return total/(len(tokens)-1)
    start=decoder.w['output.word']
    before=score(start)
    result,history=optimize(start,decoder.meanings,chunks,cfg,guard)
    after=score(result)
    if not np.isfinite(after) or after>=before:
        raise ValueError('教材平均损失未下降，不发布候选版')
    candidate=decoder.export(result)
    _,_,raw=unpack(candidate)
    sampled=sample(raw,guard())
    if sampled['weights']!=sha(raw) or sha(raw)==plan['weights']:
        raise ValueError('候选权重校验失败')
    report={'before_nll':before,'after_nll':after,'steps':history,'candidate_sha256':sha(candidate),
            'weights':sha(raw),'examples':sampled['examples']}
    guard()
    return candidate,report
