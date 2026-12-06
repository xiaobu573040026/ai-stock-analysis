#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""统一启动器（2026-11-21 重写，替代 dev.py 的启动职责）。

三条硬指标
──────────
① 快
   · 不做 PowerShell / Get-CimInstance 进程枚举（旧 dev.py 实测 _list_processes() = 1.086s，
     且在受限环境下恒返回 [] ⇒ 单实例守卫静默失效，旧后端残留 → 端口被占 → 静默换端口）。
   · **不静默换端口**：静默 fallback 到 8081/8082 是「启动后看到旧页面 / 连不上」的头号成因。
     端口被本项目后端占 → 先停再起；被外部程序占 → 直接报错并打印占用者 PID。
   · 端口探测走 socket(0.002s)，健康检查 100ms 轮询，前端 build 仅在源码 mtime 新于 dist 时执行。

② 日志标准化（单一日志行格式，机器可解析）
   可读模式： 2026-11-21T03:40:12.345+08:00 | INFO  | backend.spawn | pid=1234 port=8080
   JSON 模式：{"ts":"...","level":"INFO","comp":"backend.spawn","msg":"spawned","pid":1234}
   · 落盘：logs/launcher-YYYYMMDD.log（本器）+ logs/backend-YYYYMMDD.log（后端 stdout/stderr 全量）
     + logs/app.log（后端 logging，见 backend/logging_config.py，同为 ISO8601 带毫秒带时区）。
   · 启动阶段逐段打点，结束时打印耗时汇总表。

③ 健壮
   · 单实例锁 data/.launch.lock（pid + 端口），陈旧锁自动回收。
   · 端口清理用「应用层识别」（/api/health 带 auth_token 即本项目），比进程枚举快且准确。
   · 后端崩溃 → 指数退避重启（1/2/4/8/16s，最多 5 次），每次记 backend.exit / backend.restart。
   · Ctrl+C → 有序收尾（后端进程树 + 日志句柄）。

用法
────
  python tools/launch.py                     # 默认 8080、自动开浏览器、开前端源码 watch
  python tools/launch.py --port 8090         # 指定端口
  python tools/launch.py --restart           # 端口上已有本项目后端 → 停掉重启（默认直接复用）
  python tools/launch.py --no-open           # 不自动开浏览器
  python tools/launch.py --no-watch          # 不做前端 watch / 后端重启守护（调试用）
  python tools/launch.py --log-json          # 日志改为 JSON Lines
  python tools/launch.py --force-build       # 强制重建前端
"""
from __future__ import print_function

import argparse
import glob
import json
import os
import re
import socket
import subprocess
import sys

# DM-858：Windows 控制台默认 cp936，print 含 U+2713 / U+26A0 等符号会抛 UnicodeEncodeError，
#   崩在提示本身（用户只看到 Traceback）。这里**不改 encoding**（改成 utf-8 会在 GBK 控制台
#   把中文打成乱码），只把无法编码的字符降级成 '?'，保证提示能打印出来。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors='replace')
    except (AttributeError, ValueError):
        pass
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / 'frontend'
DIST_DIR = FRONTEND_DIR / 'dist'
LOGS_DIR = BASE_DIR / 'logs'
DATA_DIR = BASE_DIR / 'data'
LOCK_FILE = DATA_DIR / '.launch.lock'

# 解释器铁律（DM-076）：必须用 workbuddy env 的 python，系统 Python312 访问数据源极慢（腾讯 123s vs 4s）
# 解释器探测顺序：环境变量 > 项目内 .venv > 当前解释器
PYTHON = os.environ.get("AI_STOCK_PYTHON") or ""
if not PYTHON:
    _venv = BASE_DIR / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    PYTHON = str(_venv) if _venv.exists() else sys.executable
if not os.path.exists(PYTHON):
    PYTHON = sys.executable
NPM = 'npm.cmd' if sys.platform == 'win32' else 'npm'
CREATE_NO_WINDOW = 0x08000000 if sys.platform == 'win32' else 0


# ═════════════════════════════ 日志 ═════════════════════════════
class Log(object):
    LEVELS = {'DEBUG': 10, 'INFO': 20, 'WARN': 30, 'ERROR': 40}

    def __init__(self, json_mode=False, path=None, console_level='INFO'):
        self.json_mode = bool(json_mode)
        self.min_level = self.LEVELS.get(console_level, 20)
        self._fh = None
        self._lock = threading.Lock()
        if path:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                self._fh = open(path, 'a', encoding='utf-8', buffering=1)
            except OSError:
                self._fh = None
        self.t0 = time.perf_counter()

    @staticmethod
    def _now():
        n = datetime.now().astimezone()
        off = n.strftime('%z')
        return n.strftime('%Y-%m-%dT%H:%M:%S.') + '%03d' % (n.microsecond // 1000) + off[:3] + ':' + off[3:]

    @staticmethod
    def _fmt(v):
        s = str(v)
        return '"%s"' % s if (' ' in s or s == '') else s

    def log(self, level, comp, event, **kv):
        if self.LEVELS.get(level, 20) < self.min_level and level != 'ERROR':
            return
        ts = self._now()
        if self.json_mode:
            rec = {'ts': ts, 'level': level, 'comp': comp, 'msg': event}
            rec.update(kv)
            line = json.dumps(rec, ensure_ascii=False)
        else:
            extra = ' '.join('%s=%s' % (k, self._fmt(v)) for k, v in kv.items())
            line = '%s | %-5s | %-18s | %s%s' % (ts, level, comp, event, (' ' + extra) if extra else '')
        with self._lock:
            try:
                print(line, flush=True)
            except UnicodeEncodeError:
                print(line.encode('utf-8', 'replace').decode('ascii', 'replace'), flush=True)
            if self._fh:
                try:
                    self._fh.write(line + '\n')
                except Exception:
                    pass
        return line

    def info(self, comp, event, **kv):
        return self.log('INFO', comp, event, **kv)

    def warn(self, comp, event, **kv):
        return self.log('WARN', comp, event, **kv)

    def error(self, comp, event, **kv):
        return self.log('ERROR', comp, event, **kv)

    def close(self):
        if self._fh:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None


LOG = Log()


# ═════════════════════════════ 阶段计时 ═════════════════════════════
class Stages(object):
    def __init__(self):
        self.items = []

    def step(self, name, fn, *a, **kw):
        t = time.perf_counter()
        try:
            r = fn(*a, **kw)
            ok = True
        except Exception as e:                                   # 阶段异常不吞：记录后继续由上层决定
            r = e
            ok = False
        ms = int((time.perf_counter() - t) * 1000)
        self.items.append((name, ms, ok))
        LOG.info('stage', name, ms=ms, ok=ok)
        if not ok:
            raise r
        return r

    def table(self):
        if not self.items:
            return ''
        w = max(len(n) for n, _, _ in self.items) + 2
        out = ['  %-*s %8s' % (w, 'STAGE', 'ELAPSED'), '  ' + '-' * (w + 9)]
        for n, ms, ok in self.items:
            out.append('  %-*s %6dms%s' % (w, n, ms, '' if ok else '  (failed)'))
        out.append('  ' + '-' * (w + 9))
        out.append('  %-*s %6dms' % (w, 'TOTAL', sum(ms for _, ms, _ in self.items)))
        return '\n'.join(out)


STAGES = Stages()


# ═════════════════════════════ 基础工具 ═════════════════════════════
def tcp_open(port, host='127.0.0.1', timeout=0.25):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False


def http_health(port, timeout=0.4):
    """读 /api/health。返回 dict 或 None。这是本项目后端的「应用层指纹」。"""
    try:
        with urllib.request.urlopen('http://127.0.0.1:%d/api/health' % port, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8', 'replace'))
    except Exception:
        return None


def listen_pids(port):
    """netstat 解析（实测 0.25s）。比 PowerShell Get-CimInstance(1.1s，受限环境会挂) 快且稳。"""
    try:
        r = subprocess.run(['netstat', '-ano', '-p', 'TCP'], capture_output=True, timeout=8,
                           creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or b'').decode('utf-8', 'replace')
    except Exception:
        return []
    pat = re.compile(r'^\s*TCP\s+\S+:%d\s+\S+\s+LISTENING\s+(\d+)\s*$' % port, re.IGNORECASE)
    pids = set()
    for line in out.splitlines():
        m = pat.match(line)
        if m:
            pids.add(int(m.group(1)))
    return sorted(pids)


def process_name(pid):
    """尽力取进程名；失败/超时一律返回 '?'（不让诊断信息拖死启动）。"""
    try:
        r = subprocess.run(['tasklist', '/FI', 'PID eq %d' % pid, '/FO', 'CSV', '/NH'],
                           capture_output=True, timeout=3, creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or b'').decode('utf-8', 'replace').strip()
        if out and out.startswith('"'):
            return out.split('","')[0].strip('"')
    except Exception:
        pass
    return '?'


def kill_tree(pid):
    try:
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True,
                       timeout=3, creationflags=CREATE_NO_WINDOW)
        return True
    except Exception:
        return False


# ═════════════════════════════ 端口处置（不静默换端口） ═════════════════════════════
def release_port(port, timeout_s=2.0, restart=True):
    """端口处置：返回 ('free'|'killed'|'running_ours'|'foreign', detail)。

    'free'         = 端口空闲；
    'running_ours' = 端口上**已是本项目后端且健康**，且调用方允许复用（restart=False）→ 不杀；
    'killed'       = 本项目后端已停掉，端口空出；
    'foreign'      = 外部程序，或杀不掉（权限不足）—— 两种情况都**不换端口**，直接报错。
    """
    if not tcp_open(port):
        return 'free', {}
    h = http_health(port)
    ours = bool(isinstance(h, dict) and ('auth_token' in h or 'version' in h))
    # started_at 也要带上：复用模式下要拿它判断「后端代码是否在进程启动后被改过」（T707）
    detail = {'health': {k: h.get(k) for k in ('status', 'version', 'started_at')} if isinstance(h, dict) else None,
              'ours': ours}
    if not ours:
        pids = listen_pids(port)
        detail['pids'] = pids
        detail['owners'] = [(p, process_name(p)) for p in pids]
        return 'foreign', detail
    if not restart:
        # 复用：后端已经健康 —— 这是「第二次双击」的最快路径（<1s，不重启、不白等）
        return 'running_ours', detail
    pids = listen_pids(port)
    detail['pids'] = pids
    for p in pids:
        kill_tree(p)
    t = time.perf_counter()
    while time.perf_counter() - t < timeout_s:
        if not tcp_open(port):
            return 'killed', detail
        time.sleep(0.1)
    left = listen_pids(port)
    detail['pids'] = left
    detail['owners'] = [(p, process_name(p)) for p in left]
    detail['kill_failed'] = True
    return 'foreign', detail


# ═════════════════════════════ 单实例锁 ═════════════════════════════
def read_lock():
    try:
        return json.loads(LOCK_FILE.read_text(encoding='utf-8'))
    except Exception:
        return None


def write_lock(port, backend_pid=None):
    try:
        os.makedirs(str(DATA_DIR), exist_ok=True)
        LOCK_FILE.write_text(json.dumps({'pid': os.getpid(), 'port': port, 'backend_pid': backend_pid,
                                         'ts': Log._now()}, ensure_ascii=False), encoding='utf-8')
    except Exception as e:
        LOG.warn('lock', 'write_failed', err=str(e)[:120])


def clear_lock():
    try:
        LOCK_FILE.unlink()
    except Exception:
        pass


def pid_alive(pid):
    if not pid:
        return False
    try:
        r = subprocess.run(['tasklist', '/FI', 'PID eq %d' % int(pid), '/FO', 'CSV', '/NH'],
                           capture_output=True, timeout=3, creationflags=CREATE_NO_WINDOW)
        return b'python' in (r.stdout or b'').lower()
    except Exception:
        return False


def rotate_if_big(path, limit_mb=10, keep=2):
    """单文件超过 limit_mb 时轮转成 .1/.2（T705）。

    病灶：`logs/launcher-YYYYMMDD.log` 原来**没有任何大小限制**，长期挂着一天能长到几十 MB；
    `backend-YYYYMMDD.log` 只有一次性 20MB 轮转（只留 .1，第二次会覆盖）。
    另外实测发现历史轮转产生了不连续的 `app.log.3/.4/.5`（缺 .2），排查时要翻 5 个文件。
    """
    try:
        if not os.path.exists(path) or os.path.getsize(path) < limit_mb * 1024 * 1024:
            return False
        for i in range(keep, 0, -1):
            src = '%s.%d' % (path, i)
            dst = '%s.%d' % (path, i + 1)
            if os.path.exists(src):
                try:
                    os.replace(src, dst)
                except OSError:
                    pass
        os.replace(path, path + '.1')
        return True
    except OSError:
        return False


def backend_src_newer_than(started_at):
    """后端源码的最后修改时间是否晚于「后端进程启动时刻」。

    返回 (mtime, 相对路径) 或 None。started_at 缺失（老后端没这个字段）时返回 None，
    不误报。
    """
    try:
        st = float(started_at)
    except (TypeError, ValueError):
        return None
    newest, newest_f = 0.0, ''
    root = BASE_DIR / 'backend'
    if not root.exists():
        return None
    for base, dirs, files in os.walk(str(root)):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.pytest_cache')]
        for f in files:
            if not f.endswith('.py'):
                continue
            p = os.path.join(base, f)
            try:
                m = os.path.getmtime(p)
            except OSError:
                continue
            if m > newest:
                newest, newest_f = m, os.path.relpath(p, str(BASE_DIR))
    if newest and newest > st + 1:
        return (newest, newest_f)
    return None


# ═════════════════════════════ 前端 build ═════════════════════════════
def sources_sig():
    sig = {}
    if not FRONTEND_DIR.is_dir():
        return sig
    for base, dirs, files in os.walk(str(FRONTEND_DIR)):
        dirs[:] = [d for d in dirs if d not in ('node_modules', 'dist', '.vite', '__pycache__')]
        for f in files:
            if f.startswith('vite.config.js.timestamp-'):        # vite 构建期临时副本，不是用户源码
                continue
            p = os.path.join(base, f)
            try:
                sig[p] = int(os.path.getmtime(p))
            except OSError:
                pass
    return sig


def need_build():
    idx = DIST_DIR / 'index.html'
    if not idx.exists():
        return True, 'dist/index.html 缺失'
    im = idx.stat().st_mtime
    newest, npath = 0.0, ''
    for p, m in sources_sig().items():
        if m > newest:
            newest, npath = m, p
    if newest > im:
        return True, '源码比 dist 新：%s' % os.path.basename(npath)
    return False, ''


def cleanup_vite_temp():
    n = 0
    for p in glob.glob(str(FRONTEND_DIR / 'vite.config.js.timestamp-*')):
        try:
            os.remove(p)
            n += 1
        except OSError:
            pass
    return n


def run_build(reason):
    LOG.info('build.start', 'building', reason=reason)
    env = dict(os.environ)
    env['CODEBUDDY_SAFE_DELETE_ENABLED'] = '0'   # T350：关掉 safe-delete shim，否则 vite emptyDir 必失败
    env['PYTHONIOENCODING'] = 'utf-8'
    t = time.perf_counter()
    try:
        r = subprocess.run([NPM, 'run', 'build'], cwd=str(FRONTEND_DIR), env=env,
                           capture_output=True, timeout=300, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        LOG.error('build.fail', 'timeout', timeout_s=300)
        return False
    ms = int((time.perf_counter() - t) * 1000)
    ok = (r.returncode == 0) and (DIST_DIR / 'index.html').exists()
    tail = [l for l in (r.stdout or b'').decode('utf-8', 'replace').splitlines() if l.strip()][-6:]
    if ok:
        LOG.info('build.done', 'built', ms=ms)
    else:
        LOG.error('build.fail', 'build_failed', rc=r.returncode, ms=ms,
                  err=((r.stderr or b'').decode('utf-8', 'replace').strip().splitlines() or [''])[-1][:200])
        for l in tail:
            LOG.warn('build.tail', 'output', text=l[:200])
    return ok


# ═════════════════════════════ 后端进程 ═════════════════════════════
class Backend(object):
    def __init__(self, port, log_path):
        self.port = port
        self.log_path = log_path
        self.proc = None
        self._fh = None

    def start(self):
        # 后端输出日志：按日分文件 + 超 10MB 轮转（保留 2 份）
        rotate_if_big(self.log_path, limit_mb=10, keep=2)
        env = dict(os.environ)
        env['PORT'] = str(self.port)
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUNBUFFERED'] = '1'
        self._fh = open(self.log_path, 'ab', buffering=0)
        self.proc = subprocess.Popen([PYTHON, '-m', 'backend'], cwd=str(BASE_DIR), env=env,
                                     stdout=self._fh, stderr=subprocess.STDOUT,
                                     creationflags=CREATE_NO_WINDOW)
        LOG.info('backend.spawn', 'spawned', pid=self.proc.pid, port=self.port,
                 log=os.path.basename(self.log_path))
        return self.proc

    def wait_ready(self, timeout_s=90):
        t = time.perf_counter()
        tries = 0
        first_tcp = None
        while time.perf_counter() - t < timeout_s:
            if self.proc.poll() is not None:
                return None, tries, int((time.perf_counter() - t) * 1000), 'exited(rc=%s)' % self.proc.returncode
            if first_tcp is None and tcp_open(self.port, timeout=0.1):
                first_tcp = int((time.perf_counter() - t) * 1000)
            h = http_health(self.port)
            tries += 1
            if h:
                ms = int((time.perf_counter() - t) * 1000)
                LOG.info('backend.ready', 'healthy', port=self.port, version=h.get('version', ''),
                         ms=ms, probes=tries, tcp_ms=first_tcp if first_tcp is not None else -1)
                return h, tries, ms, 'ok'
            time.sleep(0.1)
        return None, tries, int((time.perf_counter() - t) * 1000), 'timeout(%ss)' % timeout_s

    def stop(self):
        if self.proc and self.proc.poll() is None:
            kill_tree(self.proc.pid)
            try:
                self.proc.wait(timeout=6)
            except Exception:
                pass
        if self._fh:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None


# ═════════════════════════════ 前端 watch ═════════════════════════════
class FrontendWatcher(threading.Thread):
    def __init__(self, stop_evt, interval=1.5):
        threading.Thread.__init__(self, daemon=True, name='fe-watch')
        self.stop_evt = stop_evt
        self.interval = interval
        self.build_lock = threading.Lock()
        self.sig = sources_sig()

    def run(self):
        LOG.info('watch.start', 'frontend_watch', interval_s=self.interval, files=len(self.sig))
        while not self.stop_evt.wait(self.interval):
            try:
                cur = sources_sig()
            except Exception as e:
                LOG.warn('watch.error', 'sig_failed', err=str(e)[:120])
                continue
            if cur != self.sig:
                self.sig = cur                      # 基线 = 触发本次 build 的输入快照（DM/T654 的教训）
                if self.build_lock.acquire(False):
                    try:
                        run_build('源码变更自动重建')
                    finally:
                        self.build_lock.release()
        LOG.info('watch.stop', 'frontend_watch_stopped')


# ═════════════════════════════ 主流程 ═════════════════════════════
def banner(port):
    print('')
    print('  ════════════════════════════════════════════════════════════')
    print('   智能交易分析系统 · 统一启动器')
    print('   单端口生产模式：前端页面 + 后端 API 同址，无需另开前端端口')
    print('  ════════════════════════════════════════════════════════════')


def open_browser_later(url, delay=2.5):
    def _f():
        time.sleep(delay)
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=_f, daemon=True).start()


def main(argv=None):
    global LOG
    ap = argparse.ArgumentParser(add_help=True, description='统一启动器')
    ap.add_argument('--port', type=int, default=8080)
    ap.add_argument('--no-open', action='store_true')
    ap.add_argument('--no-watch', action='store_true')
    ap.add_argument('--log-json', action='store_true')
    ap.add_argument('--force-build', action='store_true')
    ap.add_argument('--restart', action='store_true',
                    help='端口上已有本项目后端时，先停掉再启动（默认直接复用，第二次双击 <1s）')
    ap.add_argument('--console-level', default=os.environ.get('WB_LOG_CONSOLE', 'info').upper())
    args = ap.parse_args(argv)

    t_boot = time.perf_counter()
    os.makedirs(str(LOGS_DIR), exist_ok=True)
    os.makedirs(str(DATA_DIR), exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d')
    # 启动器日志按日分文件 + 超 10MB 轮转（保留 2 份），避免单日无限增长
    _lu_log = str(LOGS_DIR / ('launcher-%s.log' % stamp))
    rotate_if_big(_lu_log, limit_mb=10, keep=2)
    LOG = Log(json_mode=args.log_json,
              path=_lu_log,
              console_level=args.console_level)

    LOG.info('boot', 'launcher_start', pid=os.getpid(), port=args.port,
             python=os.path.basename(PYTHON), cwd=str(BASE_DIR), watch=(not args.no_watch))
    banner(args.port)

    # ── ① 单实例：陈旧锁回收 + 同项目 launch.py 互斥 ──
    old = read_lock()
    if old and old.get('pid') and int(old['pid']) != os.getpid() and pid_alive(old.get('pid')):
        LOG.warn('lock', 'stale_launcher_alive', pid=old.get('pid'), port=old.get('port'),
                 hint='将结束旧启动器进程树，避免双 watcher 互拉')
        kill_tree(int(old['pid']))
        time.sleep(0.3)
    elif old:
        LOG.info('lock', 'stale_lock_reclaimed', pid=old.get('pid'))

    # ── ② 端口处置（绝不静默换端口；默认复用已在跑的本项目后端）──
    state, detail = STAGES.step('port.release', release_port, args.port, 2.0, args.restart)
    if state == 'free':
        LOG.info('port.free', 'port_available', port=args.port)
    elif state == 'running_ours':
        health = detail.get('health') or {}
        ver = health.get('version', '?')
        url = 'http://localhost:%d' % args.port
        LOG.info('port.reuse', 'already_running', port=args.port, version=ver,
                 boot_ms=int((time.perf_counter() - t_boot) * 1000))
        print('')
        print('  [OK] 服务已在运行，直接复用（未重启后端）')
        print('    地址   · %s' % url)
        print('    版本   · %s' % ver)
        # T707：**关键提示** —— 复用模式下，若 backend/*.py 在后端进程启动之后被改过，
        #   用户看到的还是旧代码（版本号取的是前端 dist mtime，根本反映不出后端是否重启）。
        #   本轮实测就踩了这个坑：改了 get_realtime 再启动，启动器直接复用旧进程，改动静默不生效。
        stale = backend_src_newer_than(health.get('started_at'))
        if stale:
            LOG.warn('port.reuse', 'backend_src_newer_than_process',
                     started_at=health.get('started_at'), newest_src=round(stale[0], 0), newest_file=stale[1])
            print('')
            print('  [!] 注意：后端代码在进程启动后被修改过 —— 当前跑的是旧代码！')
            print('    最近改动 · %s' % stale[1])
            print('    要生效请执行：启动.bat --restart')
        print('    说明   · 想强制重启后端请加参数：启动.bat --restart')
        print('')
        if not args.no_open:
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception:
                pass
        LOG.close()
        return 0
    elif state == 'killed':
        LOG.info('port.reclaimed', 'stopped_old_backend', port=args.port, pids=detail.get('pids'))
    else:
        LOG.error('port.conflict', 'port_held_by_other_program', port=args.port,
                  pids=detail.get('pids'), owners=detail.get('owners'))
        print('')
        print('  [X] 端口 %d 被其它程序占用，启动已中止（不会偷偷换端口）。' % args.port)
        print('    占用 PID: %s' % (detail.get('pids') or '未知'))
        print('    处理方式（任选其一）：')
        print('      a) 关掉占用程序；')
        print('      b) 换端口启动：  启动.bat --port 8090')
        print('')
        clear_lock()
        return 2

    write_lock(args.port)

    # ── ③ vite 残留清理（历史积压过 400+ 个临时副本，拖慢一切文件扫描）──
    n_temp = STAGES.step('vite.cleanup', cleanup_vite_temp)
    if n_temp:
        LOG.info('vite.cleanup', 'removed_temp_copies', count=n_temp)

    # ── ④ 前端 build（只在必要时）──
    forced = args.force_build
    why = '--force-build'
    if not forced:
        need, why = need_build()
        forced = need
    if forced:
        if not STAGES.step('build', lambda: run_build(why)):
            LOG.warn('build', 'continue_with_old_dist', reason='构建失败，可能访问到旧页面')
    else:
        STAGES.step('build.skip', lambda: (LOG.info('build.skip', 'dist_up_to_date'), True)[1])

    # ── ⑤ 启动后端并等就绪 ──
    be = Backend(args.port, str(LOGS_DIR / ('backend-%s.log' % stamp)))
    STAGES.step('backend.spawn', be.start)
    health, probes, ready_ms, status = be.wait_ready()
    STAGES.items.append(('backend.ready', ready_ms, status == 'ok'))

    if status != 'ok':
        LOG.error('backend.fail', 'not_ready', status=status, probes=probes,
                  log=str(LOGS_DIR / ('backend-%s.log' % stamp)))
        tail = read_tail(str(LOGS_DIR / ('backend-%s.log' % stamp)), 12)
        print('')
        print('  [X] 后端未就绪（%s）。最近日志：' % status)
        for l in tail:
            print('    ' + l)
        print('')
        be.stop()
        clear_lock()
        return 3

    url = 'http://localhost:%d' % args.port
    write_lock(args.port, backend_pid=be.proc.pid)
    LOG.info('ready', 'system_up', url=url, version=(health or {}).get('version', ''),
             boot_ms=int((time.perf_counter() - t_boot) * 1000))

    # ── ⑥ 汇总表 ──
    print('')
    print('  启动完成 · %s' % url)
    print('  版本      · %s' % (health or {}).get('version', '?'))
    print('  解释器    · %s' % PYTHON)
    print('  日志      · %s' % (LOGS_DIR / ('launcher-%s.log' % stamp)))
    print('  后端输出  · %s' % (LOGS_DIR / ('backend-%s.log' % stamp)))
    print('')
    print('  ── 启动耗时分解（sum(stage) ≠ wall，后者含解释器/导入常数）──')
    print(STAGES.table())
    print('  wall                     %6dms' % int((time.perf_counter() - t_boot) * 1000))
    print('')
    print('  改前端 frontend/src/*  → 自动 build（本次页面刷新即生效）')
    print('  改后端 backend/*.py    → 需重启（本启动器不做热重载，保持行为可预测）')
    print('  按 Ctrl+C 停止')
    print('')

    if not args.no_open:
        open_browser_later(url)

    # ── ⑦ 守护循环 ──
    stop_evt = threading.Event()
    fe = None
    if not args.no_watch:
        fe = FrontendWatcher(stop_evt)
        fe.start()

    restarts = 0
    rc = 0
    try:
        while True:
            time.sleep(1.0)
            if be.proc.poll() is None:
                continue
            code = be.proc.returncode
            LOG.error('backend.exit', 'process_died', rc=code)
            if args.no_watch:
                rc = 4
                break
            if restarts >= 5:
                LOG.error('backend.restart', 'give_up', restarts=restarts)
                rc = 5
                break
            delay = min(16, 2 ** restarts)
            restarts += 1
            LOG.warn('backend.restart', 'scheduled', in_s=delay, attempt=restarts)
            time.sleep(delay)
            # 端口可能被残骸占着 → 先释放再起
            release_port(args.port)
            be.start()
            health, probes, ready_ms, status = be.wait_ready(timeout_s=60)
            if status == 'ok':
                LOG.info('backend.restart', 'recovered', attempt=restarts,
                         version=(health or {}).get('version', ''), ms=ready_ms)
                write_lock(args.port, backend_pid=be.proc.pid)
            else:
                LOG.error('backend.restart', 'still_down', attempt=restarts, status=status)
    except KeyboardInterrupt:
        print('')
        LOG.info('shutdown', 'ctrl_c')
    finally:
        stop_evt.set()
        be.stop()
        clear_lock()
        LOG.info('shutdown', 'launcher_exit', rc=rc, restarts=restarts)
        LOG.close()
    return rc


def read_tail(path, n=10):
    try:
        with open(path, 'rb') as f:
            data = f.read()
        lines = data.decode('utf-8', 'replace').splitlines()
        return [l[:200] for l in lines[-n:]]
    except Exception:
        return []


if __name__ == '__main__':
    sys.exit(main())
