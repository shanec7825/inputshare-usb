"""Playback-only relay for the selected USB tablet. No computer or tablet mic."""
from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import os, re, subprocess, time

QUIET=0x08000000
PORT=5038

def launch_args(tool, adb, serial, port=PORT):
    if port not in (5037,5038):raise ValueError('invalid port')
    if not re.fullmatch(r'[A-Za-z0-9_-]{3,128}',serial):raise ValueError('invalid tablet')
    env=os.environ.copy()
    for x in ('ANDROID_SERIAL','ANDROID_ADB_SERVER_PORT','ANDROID_ADB_SERVER_ADDRESS',
              'ADB_SERVER_PORT','SCRCPY_SERVER_PATH'):
        env.pop(x,None)
    env['ADB']=str(adb)
    env['ADB_SERVER_SOCKET']=f'tcp:127.0.0.1:{port}'
    env['SCRCPY_SERVER_PATH']=str(tool.with_name('scrcpy-server'))
    return [str(tool),'--serial='+serial,'--no-video','--no-control','--no-window',
            '--require-audio','--audio-source=output','--force-adb-forward'],env

class _Limits(C.Structure):
    _fields_=[('processTime',C.c_int64),('jobTime',C.c_int64),('flags',W.DWORD),
              ('minSet',C.c_size_t),('maxSet',C.c_size_t),('active',W.DWORD),
              ('affinity',C.c_size_t),('priority',W.DWORD),('scheduling',W.DWORD)]
class _Io(C.Structure):
    _fields_=[(f'v{i}',C.c_uint64) for i in range(6)]
class _Extended(C.Structure):
    _fields_=[('limits',_Limits),('io',_Io)]+[(f'm{i}',C.c_size_t) for i in range(4)]

class ProcessFence:
    """Close just this process group if the panel exits, including a crash."""
    def __init__(self):
        self.k=C.WinDLL('kernel32',use_last_error=True)
        self.k.CreateJobObjectW.argtypes=[C.c_void_p,W.LPCWSTR];self.k.CreateJobObjectW.restype=W.HANDLE
        self.k.SetInformationJobObject.argtypes=[W.HANDLE,C.c_int,C.c_void_p,W.DWORD]
        self.k.AssignProcessToJobObject.argtypes=[W.HANDLE,W.HANDLE]
        self.k.CloseHandle.argtypes=[W.HANDLE]
        self.handle=self.k.CreateJobObjectW(None,None)
        if not self.handle:raise C.WinError(C.get_last_error())
        flags=_Extended();flags.limits.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.k.SetInformationJobObject(self.handle,9,C.byref(flags),C.sizeof(flags)):
            error=C.get_last_error();self.close();raise C.WinError(error)
    def add(self,p):
        if not self.k.AssignProcessToJobObject(self.handle,int(p._handle)):
            raise C.WinError(C.get_last_error())
    def close(self):
        if self.handle:self.k.CloseHandle(self.handle);self.handle=None

class Relay:
    def __init__(self,tool,adb,spawn=subprocess.Popen,fence=ProcessFence):
        self.tool=tool;self.adb=adb;self.port=PORT;self.spawn=spawn;self.fence_factory=fence
        self.serial=None;self.process=None;self.fence=None;self.ready_at=0.
        self.state='off'
    def toggle(self,serial):
        if self.serial is not None:
            self.close();return
        if serial is None:
            self.state='no-usb';return
        if not self.tool.is_file() or not self.tool.with_name('scrcpy-server').is_file():
            self.state='missing';return
        self.serial=serial;self.state='waiting'
    def _stop(self):
        owned=self.process;self.process=None
        if self.fence is not None:
            self.fence.close();self.fence=None
        elif owned is not None and owned.poll() is None:
            try:owned.terminate()
            except OSError:pass
    def close(self):
        self._stop();self.serial=None;self.state='off'
    def tick(self,serial,now=None):
        if self.serial is None:return
        now=time.monotonic() if now is None else now
        if serial!=self.serial:
            self._stop();self.state='waiting';return
        if self.process is not None:
            if self.process.poll() is not None:
                self.close();self.state='failed'
            elif now>=self.ready_at:self.state='running'
            return
        f=None;p=None
        try:
            args,env=launch_args(self.tool,self.adb,serial,self.port)
            f=self.fence_factory()
            p=self.spawn(args,cwd=self.tool.parent,env=env,stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=QUIET)
            f.add(p)
        except (OSError,ValueError):
            if p is not None:
                try:p.terminate()
                except OSError:pass
            if f is not None:f.close()
            self.close();self.state='failed';return
        self.process=p;self.fence=f;self.ready_at=now+2.;self.state='starting'
