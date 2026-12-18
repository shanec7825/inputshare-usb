"""InputShare dedicated USB file transfer, separate from text/image clipboard."""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import queue
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path, PurePosixPath

CHUNK = 256 * 1024
ANDROID_DOWNLOAD = '/storage/emulated/0/Download/'
DROP = '/sdcard/Download/InputShare'
QUIET = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CONTROL = re.compile(r'[\x00-\x1f\x7f]')
RESERVED = re.compile(r'^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)', re.I)
SERIAL = re.compile(r'[A-Za-z0-9_.-]{3,80}\Z')


class TransferError(Exception):
    pass


def safe_filename(name):
    if (not name or name in ('.', '..') or name.rstrip(' .') != name or name[0] == '-'
            or len(name.encode('utf-8')) > 235 or CONTROL.search(name)
            or any(c in name for c in '<>:"/\\|?*') or RESERVED.match(name)):
        raise TransferError('文件名不可安全跨设备传输，请先改名。')
    return name


def android_file(raw):
    raw = raw.strip()
    if raw.startswith('Download/'):
        raw = '/sdcard/' + raw
    if not raw.startswith(('/sdcard/Download/', ANDROID_DOWNLOAD)) or CONTROL.search(raw) or '\\' in raw:
        raise TransferError('请输入平板 Download 内的完整文件路径。')
    if any(p in ('.', '..', '') for p in raw.split('/')[1:]):
        raise TransferError('文件路径不可以包含相对目录或空目录名。')
    safe_filename(PurePosixPath(raw).name)
    return raw


def binary_stream(source, sink, expected, progress, stop):
    total = 0
    digest = hashlib.sha256()
    while True:
        if stop.is_set():
            raise TransferError('已取消')
        part = source.read(CHUNK)
        if not part:
            break
        if total + len(part) > expected:
            raise TransferError('文件传输时发生变化，未保存。')
        view = memoryview(part)
        while view:
            if stop.is_set():
                raise TransferError('已取消')
            written = sink.write(view)
            if not written:
                raise TransferError('传输中断，未保存。')
            view = view[written:]
        total += len(part)
        digest.update(part)
        progress(total, expected)
    if total != expected:
        raise TransferError('文件大小与预期不符，未保存。')
    return digest.hexdigest()


def commit_local(staged, destination):
    if os.name == 'nt':
        os.rename(staged, destination)  # Windows fails on any existing target
    else:
        os.link(staged, destination)  # atomic no-replace on other platforms
        staged.unlink()


def regular_input(path):
    original = Path(path)
    info = original.lstat()
    if (not stat.S_ISREG(info.st_mode) or original.is_symlink() or
            getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
        raise TransferError('请选择电脑上的普通文件。')
    safe_filename(original.name)
    return original


def show_size(value):
    size = float(value)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if size < 1024 or unit == 'TB':
            return f'{size:.1f} {unit}' if unit != 'B' else f'{int(size)} B'
        size /= 1024


class UsbFiles:
    def __init__(self, adb, port, serial, verify):
        if port not in (5037, 5038) or not SERIAL.fullmatch(serial or ''):
            raise TransferError('请先连接一台已授权的小米平板。')
        self.base = [str(adb), '-P', str(port), '-s', serial]
        self.serial, self.verify = serial, verify

    def assert_target(self):
        if self.verify() != self.serial:
            raise TransferError('平板已断开或设备发生变化。')

    def shell(self, command):
        self.assert_target()
        result = subprocess.run(self.base + ['shell', '-T', '-n', command], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
                                creationflags=QUIET)
        if result.returncode:
            raise TransferError('平板未能完成文件操作。')
        return result.stdout.decode('utf-8', 'strict').strip()

    def remote_hash(self, path):
        report = self.shell('sha256sum ' + shlex.quote(path))
        digest = report.split()[0] if report.split() else ''
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise TransferError('未取得平板文件校验值。')
        return digest

    def transfer(self, command, source, sink, size, progress, stop):
        self.assert_target()
        last_progress = [time.monotonic()]
        closed = threading.Event()
        timed_out = threading.Event()
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(self.base + ['shell', '-T'] + (['-n'] if source is None else []) + [command],
                                    stdin=subprocess.PIPE if source is not None else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE if source is None else subprocess.DEVNULL,
                                    stderr=err, bufsize=0, creationflags=QUIET)
            def watch():
                while not closed.wait(.20):
                    stalled = time.monotonic() - last_progress[0] > 30
                    if stalled or stop.is_set():
                        if stalled:
                            timed_out.set()
                        if proc.poll() is None:
                            proc.kill()
                        return
            def pulse(done, total):
                last_progress[0] = time.monotonic()
                progress(done, total)
            threading.Thread(target=watch, daemon=True).start()
            try:
                try:
                    if source is not None:
                        with proc.stdin as writer:
                            digest = binary_stream(source, writer, size, pulse, stop)
                    else:
                        with proc.stdout as reader:
                            digest = binary_stream(reader, sink, size, pulse, stop)
                    code = proc.wait(timeout=10)
                    if code:
                        raise TransferError('USB 传输中断，未保存。')
                    return digest
                except (BrokenPipeError, TimeoutError, subprocess.TimeoutExpired, TransferError):
                    if stop.is_set():
                        raise TransferError('已取消') from None
                    if timed_out.is_set():
                        raise TransferError('30 秒未收到传输数据，未保存。') from None
                    raise
            finally:
                closed.set()
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)

    def push(self, selected, progress, stop):
        selected = regular_input(selected)
        name = selected.name
        stage_dir = DROP + '/' + dt.date.today().isoformat() + '-' + uuid.uuid4().hex
        staged = stage_dir + '/.incoming'
        final = stage_dir + '/' + name
        qdir, qstage, qfinal = map(shlex.quote, (stage_dir, staged, final))
        self.shell('mkdir -p ' + DROP)
        if self.shell('readlink -f ' + DROP) != ANDROID_DOWNLOAD + 'InputShare':
            raise TransferError('平板接收目录不是下载目录，已停止。')
        self.shell('mkdir ' + qdir)
        try:
            with selected.open('rb') as source:
                size = os.fstat(source.fileno()).st_size
                if stop.is_set():
                    raise TransferError('已取消')
                digest = self.transfer('cat > ' + qstage, source, None, size, progress, stop)
            if self.remote_hash(staged) != digest:
                raise TransferError('平板收到的内容校验失败，未保存。')
            if stop.is_set():
                raise TransferError('已取消')
            self.shell('mv -n ' + qstage + ' ' + qfinal + ' && test ! -e ' + qstage + ' && test -f ' + qfinal)
            return final.removeprefix('/sdcard/')
        except BaseException:
            try:
                self.shell('rm -f ' + qstage + ' && rmdir ' + qdir)
            except Exception:
                pass
            raise

    def browse_downloads(self):
        output = self.shell("find /sdcard/Download -maxdepth 3 -type f -print0 2>/dev/null | head -c 65536")
        paths = []
        for raw in output.split('\0')[:-1]:
            try:
                full = android_file(raw)
            except TransferError:
                continue
            if PurePosixPath(full).name.startswith('.'):
                continue
            paths.append(full.removeprefix('/sdcard/').removeprefix('/storage/emulated/0/'))
        return sorted(set(paths), key=str.casefold)[:200]

    def pull_source(self, path):
        remote = android_file(path)
        canonical = self.shell('readlink -f ' + shlex.quote(remote))
        if not canonical.startswith(ANDROID_DOWNLOAD) or CONTROL.search(canonical):
            raise TransferError('只允许从平板 Download 目录取文件。')
        android_file(canonical)
        qr = shlex.quote(canonical)
        value = self.shell('test -f ' + qr + ' && stat -c %s ' + qr)
        if not re.fullmatch(r'[0-9]{1,20}', value):
            raise TransferError('读取不到平板文件大小。')
        return canonical, int(value)

    def pull(self, remote, destination, progress, stop):
        canonical, size = self.pull_source(remote)
        destination = Path(destination)
        safe_filename(destination.name)
        if os.path.lexists(destination):
            raise TransferError('同名文件已存在，请选另一个名称。')
        fd, tmp = tempfile.mkstemp(dir=destination.parent, prefix='.inputshare-', suffix='.part')
        staged = Path(tmp)
        try:
            with os.fdopen(fd, 'wb') as sink:
                if stop.is_set():
                    raise TransferError('已取消')
                digest = self.transfer('cat ' + shlex.quote(canonical), None, sink, size, progress, stop)
                sink.flush()
                os.fsync(sink.fileno())
            if self.remote_hash(canonical) != digest:
                raise TransferError('电脑收到的内容校验失败，未保存。')
            if stop.is_set():
                raise TransferError('已取消')
            try:
                commit_local(staged, destination)
            except FileExistsError:
                raise TransferError('同名文件已存在，未覆盖原文件。') from None
            return str(destination)
        finally:
            staged.unlink(missing_ok=True)


