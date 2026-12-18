"""Local stdio controller. It never records audio or reads the system clipboard."""
from __future__ import annotations
import json, os, sys, time, socket, re, queue, threading, subprocess, runpy
from pathlib import Path
from types import SimpleNamespace
import importlib.util, hashlib

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audio, usb_files
Q=getattr(subprocess,'CREATE_NO_WINDOW',0)
DEFAULT=dict(pointer=100,edge=100,clipboard='both',pan=True)
WRITE_LOCK=threading.Lock()

def prefdata(x):
    if not isinstance(x,dict):return dict(DEFAULT)
    if type(x.get('pointer'))!=int or not 60<=x['pointer']<=160:return dict(DEFAULT)
    if type(x.get('edge'))!=int or not 80<=x['edge']<=125:return dict(DEFAULT)
    if x.get('clipboard') not in ('off','receive','both') or type(x.get('pan'))!=bool:return dict(DEFAULT)
    return {k:x[k] for k in DEFAULT}
def read_json(path):
    try: return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError,TypeError):return {}
def save_pref(path,x):
    tmp=path.with_suffix('.new');path.parent.mkdir(parents=True,exist_ok=True)
    tmp.write_text(json.dumps(prefdata(x),ensure_ascii=False),encoding='utf-8');tmp.replace(path)
def emit(x):
    with WRITE_LOCK:
        print(json.dumps(x,ensure_ascii=True,separators=(',',':')),flush=True)

def adb_query(port,cmd):
    def exact(s,n):
        b=b''
        while len(b)<n:
            p=s.recv(n-len(b))
            if not p:raise OSError()
            b+=p
        return b
    with socket.create_connection(('127.0.0.1',port),.48) as s:
        q=cmd.encode('ascii');s.sendall(f'{len(q):04x}'.encode()+q)
        if exact(s,4)!=b'OKAY':raise OSError()
        n=int(exact(s,4),16)
        if n>16384: raise ValueError()
        return exact(s,n).decode('ascii','replace')
def device(port,query=adb_query):
    try: data=query(port,'host:devices-l')
    except (OSError,ValueError):return ('none',None,None)
    rows=[x.split() for x in data.splitlines() if len(x.split())>=2]
    rows=[x for x in rows if re.fullmatch(r'[\w-]{3,128}',x[0],re.ASCII) and not x[0].startswith('emulator-')]
    if not rows:return ('none',None,None)
    if len(rows)!=1:return ('several',None,None)
    row=rows[0]
    if row[1]!='device':return ('allow' if row[1]=='unauthorized' else 'offline',None,None)
    # Verify physical USB selection; never infer it from a serial-shaped string.
    try:
        if query(port,'host-usb:get-serialno')!=row[0]:return ('other',None,None)
    except (OSError,ValueError):return ('other',None,None)
    return ('ready',row[0],next((v[6:] for v in row[2:] if v.startswith('model:')),''))
def load_panel(cfg):
    loc=Path(cfg.get('legacyRoot',''))/'OnePanel'/'InputSharePanel.py'
    if not cfg.get('legacyRoot') or not loc.is_file():raise ValueError('missing legacy adapter')
    spec=importlib.util.spec_from_file_location('inputshare_local_adapter',loc)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

class Hub:
    def __init__(self,fixture=False,cfg=None,pref_path=None):
        self.fixture=fixture
        self.cfg=read_json(ROOT/'workstation.local.json') if cfg is None else cfg
        self.pref_path=pref_path or (Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'InputShareDesk'/'settings.json')
        self.p=prefdata(read_json(self.pref_path)) if not fixture else dict(DEFAULT)
        self.port=None;self.serial=None;self.model=None;self.usb='none'
        self.mouse=None;self.mouse_status='off';self.wanted=False;self.bound=None;self.intent_serial=None;self.intent_port=None
        self.last_tick=0;self.retry_at=0;self.attempt=0;self.next_stop=0
        self.events=queue.Queue();self.file_job=None;self.file_text='';self.file_pct=0
        self.app_running=True;self.notice='';self.image_proc=None
        self.legacy_root=Path(self.cfg.get('legacyRoot',''))
        self.old=None
        if not fixture and self.cfg.get('legacyRoot'):
            try:self.old=load_panel(self.cfg)
            except (OSError,ImportError,ValueError):pass
        self.audio_tool=Path(self.cfg.get('scrcpy','')) if self.cfg.get('scrcpy') else self.legacy_root/'Audio-Runtime'/'scrcpy.exe'
        self.relay=audio.Relay(self.audio_tool,Path(self.cfg.get('adb','adb.exe')))
        self.verified_image_paths={}
        if self.old:
            for port,digest in ((5037,self.old.CLIP_SHARED_SHA),(5038,'1af37da4e66a379910f5dba8df46cb82237318935db75df66593092833042bcd')):
                f=self.old.CLIP if port==5038 else self.old.CLIP.with_name('ClipDesk-Shared-5037.exe')
                try:
                    if f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest()==digest:self.verified_image_paths[port]=f
                except OSError:pass
        self.last_snapshot=None
    def adb(self):
        if self.old and self.port==5038:return self.old.ADB
        if self.cfg.get('adb'):return Path(self.cfg['adb'])
        if self.old:return self.old.SHARED_ADB
        return None
    def target(self):
        if not self.serial or self.port is None or self.fixture:return None
        s,ser,m=device(self.port)
        return ser if s=='ready' and ser==self.serial else None
    def probe(self):
        if self.fixture:return
        ports=[self.port] if self.bound or self.intent_serial or self.relay.serial or self.file_job else []
        if not ports:ports=[5038,5037] if self.old else [5037,5038]
        next_=('none',None,None)
        for p in ports:
            if not p:continue
            state,serial,model=device(p)
            if state=='ready':
                if self.cfg.get('model') and model!=self.cfg['model']:state,serial='other',None
                if self.intent_serial and (serial!=self.intent_serial or p!=self.intent_port):
                    self.stop_mouse();self.wanted=False;self.intent_serial=None;self.intent_port=None
                    self.notice='USB 目标已更换；需重新开启鼠标。'
                self.usb,self.serial,self.model,self.port=state,serial,model,p
                self.relay.port=p;adb=self.adb()
                if adb:self.relay.adb=adb
                return
            if state!='none':next_=(state,None,None)
        self.usb,self.serial,self.model=next_
        if self.mouse and not self.serial:self.stop_mouse()
    def stop_mouse(self):
        if self.mouse and self.mouse.poll() is None:
            try:self.mouse.stdin.write('STOP\n');self.mouse.stdin.flush()
            except (OSError,ValueError):pass
            self.mouse_status='stopping'
            self.next_stop=time.monotonic()+4
        else:self.mouse_status='off'
    def start_mouse(self):
        if self.fixture:return
        if self.mouse or not self.old or not self.serial or self.target()!=self.serial or self.serial!=self.intent_serial or self.port!=self.intent_port:return
        # Earlier engines may predate our cross-version panel mutex. Never stop them.
        # The portable interpreter can be this very bridge, so exclude only its own PID.
        try:others=self.old.legacy()
        except (OSError,ValueError,AttributeError,subprocess.SubprocessError):others=None
        if others is None or any(pid!=os.getpid() for pid in others):
            self.wanted=False;self.intent_serial=None;self.intent_port=None;self.mouse_status='off'
            self.notice='旧版鼠标正在运行；请先退出旧版再开启。' if others is not None else '无法核对旧版鼠标；没有启动第二套监听。'
            return
        if not self.old.PY.is_file():
            self.wanted=False;self.intent_serial=None;self.intent_port=None;self.notice='找不到配套的鼠标引擎。';return
        env={**os.environ,'INPUTSHARE_SESSION_ADB_PORT':str(self.port),'INPUTSHARE_15_PREFS':json.dumps(self.p),'INPUTSHARE_EXPECTED_USB':self.serial}
        self.bound=self.serial
        p=subprocess.Popen([str(self.old.PY),'-I','-S','-B','-X','utf8','-u',str(Path(__file__).resolve()),'--worker'],
            cwd=self.old.ENGINE,creationflags=Q,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace')
        self.mouse=p;self.mouse_status='starting'
        def lines():
            for line in p.stdout:
                s=line.strip()
                if s in ('[PANEL] control-ready','[PANEL] control-lost','[PANEL] manual-stop'):
                    self.events.put(('mark',(p,s[8:])))
            self.events.put(('endmouse',(p,p.wait())))
        threading.Thread(target=lines,daemon=True).start()
    def files(self):
        if self.fixture:raise ValueError()
        a=self.adb()
        if not a or not a.is_file() or not self.serial or self.target()!=self.serial:raise ValueError()
        s=self.serial;port=self.port
        return usb_files.UsbFiles(a,port,s,lambda: s if device(port)[1]==s else None)
    def transfer(self,req):
        if self.file_job:return
        u=self.files();stop=threading.Event();self.file_job=stop;self.file_pct=0;self.file_text='准备传输'
        def run():
            prev=[0.]
            def on(done,tot):
                now=time.monotonic()
                if done==tot or now-prev[0]>=.07:
                    prev[0]=now;self.events.put(('bytes',(done,tot)))
            try:
                if req['op']=='push':u.push(req['path'],on,stop)
                else:u.pull(req['remote'],req['path'],on,stop)
                self.events.put(('fileend','完成'))
            except (OSError,ValueError,subprocess.SubprocessError,usb_files.TransferError) as e:
                self.events.put(('fileend','已取消' if stop.is_set() else str(e) if isinstance(e,usb_files.TransferError) else '文件访问失败'))
        threading.Thread(target=run,daemon=True).start()
    def update(self):
        now=time.monotonic()
        if not self.fixture and now>=self.last_tick+1.2:self.probe();self.last_tick=now
        while not self.events.empty():
            typ,val=self.events.get_nowait()
            if typ=='mark' and self.mouse is val[0]:
                if val[1]=='manual-stop':self.wanted=False;self.intent_serial=None;self.intent_port=None;self.mouse_status='off'
                elif val[1]=='control-ready':self.mouse_status='ready';self.attempt=0
                else:self.mouse_status='lost'
            elif typ=='endmouse' and self.mouse is val[0]:
                self.mouse=None;self.bound=None;self.next_stop=0
                if self.wanted:
                    self.attempt+=1;self.retry_at=now+min(15,2**min(self.attempt,4));self.mouse_status='lost'
                    if self.attempt>=5:self.wanted=False;self.mouse_status='failed'
                else:self.mouse_status='off'
            elif typ=='bytes':
                done,total=val;self.file_pct=min(99,int(100*done/max(1,total)));self.file_text='正在校验' if done==total else usb_files.show_size(done)+' / '+usb_files.show_size(total)
            elif typ=='fileend':
                self.file_job=None;self.file_text=val;self.file_pct=100 if val=='完成' else 0
        if self.mouse and self.next_stop and now>=self.next_stop and self.mouse.poll() is None:
            self.mouse.terminate();self.next_stop=0
        if self.wanted and self.usb=='ready' and not self.mouse and now>self.retry_at:
            try:self.start_mouse()
            except OSError:self.wanted=False;self.mouse_status='failed'
        self.relay.tick(self.serial,now)
    def snap(self):
        adb=self.adb();usb_ok=self.usb=='ready'
        im=self.port in self.verified_image_paths
        s=dict(kind='state',usb=self.usb,mouse=self.mouse_status,audio=self.relay.state,files=self.file_text,pct=self.file_pct,
            busy=bool(self.file_job),images=bool(im),imageOpen=self.image_proc is not None and self.image_proc.poll() is None,
            hasMouse=bool(self.old),hasAudio=self.audio_tool.is_file() and self.audio_tool.with_name('scrcpy-server').is_file() and bool(adb and adb.is_file()),
            hasFile=bool(adb and adb.is_file()),wanted=self.wanted,notice=self.notice,**self.p)
        if self.fixture:s.update(usb='preview',mouse='off',audio='off',files='',images=False,hasMouse=False,hasAudio=False,hasFile=False)
        return s
    def command(self,cmd):
        op=cmd.get('op')
        if op=='exit':self.app_running=False;return
        if op=='prefs':
            v=prefdata(cmd['value'])
            if not self.fixture:save_pref(self.pref_path,v)
            self.p=v;self.notice='已保存 · 鼠标参数下次启动时生效' if not self.fixture else '预览设置 · 未写入电脑';return
        if self.fixture:return
        if op=='mouse':
            if self.wanted or self.mouse:self.wanted=False;self.intent_serial=None;self.intent_port=None;self.stop_mouse()
            elif self.old and self.serial and self.target()==self.serial:
                self.intent_serial=self.serial;self.intent_port=self.port;self.wanted=True;self.attempt=0;self.retry_at=0
            return
        if op=='audio':
            if not self.relay.serial and (not self.serial or self.target()!=self.serial):return
            self.relay.toggle(self.serial);return
        if op=='images' and self.old:
            if self.image_proc and self.image_proc.poll() is None:return
            if self.serial and self.target()==self.serial and self.port in self.verified_image_paths:
                f=self.verified_image_paths[self.port];self.image_proc=subprocess.Popen([str(f)],cwd=f.parent)
            return
        if op=='list':
            try:u=self.files()
            except ValueError:emit({'kind':'list','items':[],'ok':False});return
            def ls():
                try:emit({'kind':'list','items':u.browse_downloads(),'ok':True})
                except Exception:emit({'kind':'list','items':[],'ok':False})
            threading.Thread(target=ls,daemon=True).start()
        elif op in ('push','pull'):self.transfer(cmd)
        elif op=='cancel' and self.file_job:self.file_job.set()
    def close(self):
        self.wanted=False;self.stop_mouse();self.relay.close()
        if self.file_job:self.file_job.set()
        if self.mouse:
            try:self.mouse.wait(timeout=3.5)
            except subprocess.TimeoutExpired:self.mouse.terminate()
def main():
    cfg=read_json(ROOT/'workstation.local.json')
    if '--worker' in sys.argv:
        port=5037 if os.environ.get('INPUTSHARE_SESSION_ADB_PORT')=='5037' else 5038
        expected=os.environ.get('INPUTSHARE_EXPECTED_USB')
        if not expected or device(port)[1]!=expected:raise RuntimeError('target changed')
        old=load_panel(cfg);p=prefdata(json.loads(os.environ.get('INPUTSHARE_15_PREFS','{}')))
        old.prefs=lambda:p;old.engine_child();return
    h=Hub('--preview' in sys.argv,cfg=cfg);q=queue.Queue()
    def receive():
        try:
            for line in sys.stdin:
                try:
                    cmd=json.loads(line)
                    if isinstance(cmd,dict):q.put(cmd)
                except ValueError:pass
        finally:q.put({'op':'exit'})
    threading.Thread(target=receive,daemon=True).start()
    try:
        while h.app_running:
            for _ in range(32):
                try:c=q.get_nowait()
                except queue.Empty:break
                try:h.command(c)
                except (KeyError,ValueError,OSError,subprocess.SubprocessError):h.notice='操作未完成；原有内容未被覆盖。'
            if not h.app_running:break
            h.update();s=h.snap()
            if s!=h.last_snapshot:emit(s);h.last_snapshot=s
            time.sleep(.07)
    finally:h.close()
if __name__=='__main__':main()