import io, json, os, sys, tempfile, threading, unittest, subprocess
from pathlib import Path
from unittest.mock import patch
R=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(R/'backend'))
import bridge, audio, usb_files
class Tests(unittest.TestCase):
 def test_target(self):
  def q(p,x):
   return 'demo_X device model:Tablet product:test\n' if x=='host:devices-l' else 'demo_X'
  self.assertEqual(bridge.device(5037,q),('ready','demo_X','Tablet'))
  self.assertEqual(bridge.device(5038,lambda p,c: q(p,c) if c=='host:devices-l' else 'other')[0],'other')
 def test_reject_ambiguous(self):
  self.assertEqual(bridge.device(5037,lambda p,c:'dev1 device model:Test\ndev2 device model:Test')[0],'several')
  self.assertEqual(bridge.device(5037,lambda p,c:'dev1 unauthorized')[0],'allow')
  self.assertEqual(bridge.device(5037,lambda p,c:'emulator-5554 device model:emu')[0],'none')
 def test_prefs(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'settings.json';x=dict(pointer=139,edge=86,pan=False,clipboard='receive')
   bridge.save_pref(p,x);self.assertEqual(bridge.prefdata(bridge.read_json(p)),x)
   self.assertEqual(bridge.prefdata({**x,'pointer':999}),bridge.DEFAULT)
   self.assertEqual(bridge.prefdata({**x,'pan':'true'}),bridge.DEFAULT)
 def test_port_and_audio(self):
  for port in (5037,5038):
   args,e=audio.launch_args(Path('bin/scrcpy.exe'),Path('adb.exe'),'test123',port)
   self.assertIn('--serial=test123',args);self.assertIn('--audio-source=output',args)
   self.assertIn('--no-control',args);self.assertIn('--require-audio',args);self.assertEqual(e['ADB_SERVER_SOCKET'],'tcp:127.0.0.1:'+str(port))
  self.assertRaises(ValueError,audio.launch_args,Path('f'),Path('a'),'test123',5036)
 def test_offline_no_effect(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'never-write';h=bridge.Hub(True,{},p)
   with patch.object(bridge,'device',side_effect=AssertionError('device accessed')),patch('subprocess.Popen',side_effect=AssertionError('spawned')):
    h.command({'op':'prefs','value':dict(pointer=125,edge=95,pan=False,clipboard='off')})
    for cmd in ('mouse','audio','images','push','list'):h.command({'op':cmd})
    h.update();self.assertEqual(h.snap()['usb'],'preview');self.assertFalse(p.exists())
 def test_device_swap_pins(self):
  with tempfile.TemporaryDirectory() as d:
   h=bridge.Hub(False,{},Path(d)/'p');h.wanted=True;h.intent_serial='old-demo';h.intent_port=5037;h.port=5037
   with patch.object(bridge,'device',return_value=('ready','new-demo','T')):h.probe()
   self.assertFalse(h.wanted);self.assertIsNone(h.intent_serial);self.assertIn('更换',h.notice)
 def test_image_single_instance(self):
  h=bridge.Hub(True,{});h.fixture=False;h.old=object()
  from unittest.mock import Mock
  h.image_proc=Mock();h.image_proc.poll.return_value=None
  with patch('subprocess.Popen',side_effect=AssertionError('spawned')):h.command({'op':'images'})
 def test_pre_mutex_legacy_guard(self):
  from unittest.mock import Mock
  for pids,reason in (([os.getpid(),111111],'旧版鼠标正在运行'),(None,'无法核对'),([os.getpid()],'找不到配套')):
   h=bridge.Hub(True,{});h.fixture=False;h.old=Mock()
   h.old.legacy.return_value=pids;h.old.PY.is_file.return_value=False
   h.wanted=True;h.port=h.intent_port=5037;h.serial=h.intent_serial='test_demo'
   with patch.object(h,'target',return_value=h.serial),patch.object(subprocess,'Popen',side_effect=AssertionError('started duplicate')):
    h.start_mouse()
   self.assertFalse(h.wanted);self.assertIn(reason,h.notice)
 def test_clipboard_and_audio_off_on_open(self):
  with tempfile.TemporaryDirectory() as d:
   h=bridge.Hub(False,{},Path(d)/'p');self.assertFalse(h.wanted);self.assertEqual(h.relay.state,'off');self.assertIsNone(h.image_proc)
 def test_byte_roundtrip(self):
  data=bytes(range(256))*3000;sink=io.BytesIO();counts=[]
  digest=usb_files.binary_stream(io.BytesIO(data),sink,len(data),lambda a,b:counts.append(a),threading.Event())
  self.assertEqual(sink.getvalue(),data);self.assertEqual(counts[-1],len(data));self.assertTrue(counts==sorted(counts))
  import hashlib
  self.assertEqual(digest,hashlib.sha256(data).hexdigest())
 def test_target_recheck(self):
  with self.assertRaises(usb_files.TransferError):usb_files.UsbFiles('adb',5037,'tablet',lambda:'other').assert_target()
 def test_invalid_dest(self):
  for s in ('../bad','/sdcard/Download/../a','/sdcard/Pictures/a','/sdcard/Download/CON.bin'):
   with self.assertRaises(usb_files.TransferError):usb_files.android_file(s)
 def test_stream_cancel(self):
  stop=threading.Event();stop.set()
  self.assertRaises(usb_files.TransferError,usb_files.binary_stream,io.BytesIO(b'x'),io.BytesIO(),1,lambda a,b:None,stop)
 def test_no_overwrite(self):
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'staged';b=Path(d)/'old';a.write_bytes(b'X');b.write_bytes(b'Y')
   with self.assertRaises(FileExistsError):usb_files.commit_local(a,b)
   self.assertEqual(b.read_bytes(),b'Y')
 def test_subprocess_entry(self):
  p=subprocess.Popen([sys.executable,'-I','-B','-X','utf8','-u',str(R/'backend'/'bridge.py'),'--preview'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
  try:
   self.assertEqual(json.loads(p.stdout.readline())['usb'],'preview')
   cmd={'op':'prefs','value':dict(pointer=127,edge=107,pan=False,clipboard='off')}
   p.stdin.write(json.dumps(cmd)+'\n');p.stdin.flush()
   self.assertEqual(json.loads(p.stdout.readline())['pointer'],127)
   p.stdin.write('{"op":"exit"}\n');p.stdin.flush()
   p.communicate(timeout=5);self.assertEqual(p.returncode,0)
  finally:
   if p.poll() is None:p.kill();p.communicate()
if __name__=='__main__':unittest.main()
