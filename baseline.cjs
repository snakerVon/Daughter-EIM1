// Read-only reproduction of Step 400 from the pinned local sampler.
const fs = require('node:fs'), vm = require('node:vm'), crypto = require('node:crypto');
const html = fs.readFileSync(__dirname+'/index.html','utf8');
const sha = data => crypto.createHash('sha256').update(data).digest('hex');
if(sha(html)!=='c63d48945f63dbf77edc9207ca768ef8b41fa70145e2579eed18fc59fbc7ff2f') throw Error('Sampler changed');
const meta=JSON.parse(html.match(/const meta = (.*);/)[1]);
const bytes=process.argv.includes('--weights')?fs.readFileSync(0):Buffer.from(html.match(/const packed = (.*);/)[1].slice(1,-1),'base64');
if(bytes.length!==2555904)throw Error('Unexpected tensor length');
const worker=html.match(/<script type="text\/plain" id="worker">([\s\S]*?)<\/script>/)[1];
const self={postMessage(event){
  if(event.error) throw Error(event.error);
  if(event.text) self.last=event.text;
}};
const context=vm.createContext({self});
vm.runInContext(worker,context);
self.onmessage({data:{meta,bytes:Uint8Array.from(bytes).buffer}});
if(process.argv.includes('--check')){
  const output=vm.runInContext(`const ctx=model.context();ctx.write('~我是不是我？');Array.from(ctx.logProbs())`,context);
  process.stdout.write(JSON.stringify(output));process.exit(0);
}
const examples=[];
for(const prompt of ['今夜的月','春風又來','你還記得嗎？','我是不是我？']){
  const config={input:'~'+prompt,length:80,temperature:0.85,count:1,seed:42};
  if([...config.input].some(c=>!meta.page.includes(c))) throw Error('Unsupported character');
  self.last='';self.onmessage({data:config});
  if([...self.last].length!==config.length) throw Error('Incomplete sample');
  examples.push({...config,output:self.last});
}
process.stdout.write(JSON.stringify({sampler:sha(html),weights:sha(bytes),examples}));
