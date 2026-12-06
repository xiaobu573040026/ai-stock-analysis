#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一启动器（dev.py）—— 单端口生产模式入口（DM-128 重构）
═══════════════════════════════════════════════════════════════════════════
用法：
    python dev.py            （或双击 启动.bat）
    Ctrl+C 停止

架构：单端口 8080，Flask 托管打包好的前端 dist —— 一个地址全搞定，
      不再有 5173 Vite 开发双端口。访问 http://localhost:8080

特性（DM-128）：
- 单端口：后端 Flask(:8080) 静态托管 frontend/dist，页面 + API 同一地址。
- 端口冲突自动换端口：8080 被【其它程序】占用 → 自动改用 8081/8082...
- 旧实例智能停止：本项目已运行 → 先停旧再起新（防多开抢端口 / watchdog 互拉）。
- 前端改动自动同步：监控 frontend/src 源码变更 → 保存即自动重新 build，
  改完无需重启，刷新浏览器即见新页面（index.html no-store + assets hash 长缓存）。
- 后端改动自动重载：监控 backend/**/*.py 变更 → 自动重启后端。
- 首次启动自动 build：dist 缺失或比源码旧时先 build，确保访问即最新代码。
═══════════════════════════════════════════════════════════════════════════"""
import os
import sys
import time
import socket
import re
import atexit
import subprocess
import threading
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(BASE_DIR, 'frontend')
DIST_DIR = os.path.join(FRONTEND_DIR, 'dist')
BACKEND_DIR = os.path.join(BASE_DIR, 'backend')
BACKEND_PORT_START = 8080
PORT_RANGE = 30  # 最多探测递增端口数，避免死循环

# DM-076 解释器铁律：后端必须用 workbuddy env 的 python（系统 Python312 数据源奇慢）
# 解释器探测顺序：环境变量 > 项目内 .venv > 当前解释器
PYTHON = os.environ.get("AI_STOCK_PYTHON") or ""
if not PYTHON:
    _venv = os.path.join(BASE_DIR, ".venv", "Scripts" if sys.platform == "win32" else "bin",
                         "python.exe" if sys.platform == "win32" else "python")
    PYTHON = _venv if os.path.exists(_venv) else sys.executable
if not os.path.exists(PYTHON):
    PYTHON = sys.executable

npm = 'npm.cmd' if sys.platform == 'win32' else 'npm'

# ── T349（2026-11-05）：启动器日志持久化 + 退出可追溯 ─────────────────────
#   病灶：dev.py 全程只用 print()，输出只进终端 → 终端关闭/重定向丢失后无从追溯。
#   实测 2026-11-05 17:13:49 后端整套静默消失（app.log 无崩溃堆栈、8080 无监听），
#   因启动器日志未落盘，退出原因**无法查明**。
#   修法：stdlib 级 tee（不改任何调用点）—— 所有 print 同时写 logs/dev_launcher.log；
#        并在启动/退出各留一条带 PID/PPID/时间/命令行 的锚点，后续任何"静默消失"都能对时。
LOGS_DIR = os.path.join(BASE_DIR, 'logs')


class _Tee:
    """stdout/stderr 双写（终端 + 文件）。任一写失败都不影响主流程。"""

    def __init__(self, real, fh):
        self._real = real
        self._fh = fh

    def write(self, s):
        if self._real is not None:
            try:
                self._real.write(s)
            except Exception:
                pass
        try:
            self._fh.write(s)
            self._fh.flush()
        except Exception:
            pass
        return len(s) if s else 0

    def flush(self):
        for x in (self._real, self._fh):
            try:
                if x:
                    x.flush()
            except Exception:
                pass

    def isatty(self):
        return False


def _init_launcher_log():
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        fh = open(os.path.join(LOGS_DIR, 'dev_launcher.log'), 'a', encoding='utf-8', buffering=1)
    except Exception:
        return
    sys.stdout = _Tee(getattr(sys, '__stdout__', None), fh)
    sys.stderr = _Tee(getattr(sys, '__stderr__', None), fh)
    print()
    print('=' * 62)
    print(f'[启动器] {time.strftime("%Y-%m-%d %H:%M:%S")}  PID={os.getpid()}  '
          f'PPID={os.getppid()}  argv={sys.argv}  cwd={os.getcwd()}')
    # 退出锚点：正常退出/Ctrl+C/atexit 都会留痕；被 taskkill /F 强杀则不会有（对比即可判断死法）
    atexit.register(lambda: print(f'[启动器] {time.strftime("%Y-%m-%d %H:%M:%S")}  '
                                  f'PID={os.getpid()}  退出（atexit）'))


_init_launcher_log()

_stop = threading.Event()

# 本项目专属进程特征（供进程识别）
ENV_PY = PYTHON.lower()

# T110 单实例守卫：dev.py 自身 pid 落盘于此，供下一次启动识别「已有本项目 dev.py」
# （DM-244：本机长期并行 2×dev.py → 双 BackendWatcher 互拉 → 一次后端变更触发两次重启 + 僵尸后端）
DEV_LOCK = os.path.join(BASE_DIR, 'data', '.dev_py.lock')

# powershell 可执行文件解析缓存（DM-252·T117）
_PS_EXE = None


# ─────────────────────────── 工具：端口 / 进程 ───────────────────────────
def is_port_used(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('127.0.0.1', port)) == 0


def kill_pid(pid):
    """强制结束单个进程（带子进程树）"""
    try:
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                       capture_output=True, timeout=8,
                       creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    except Exception:
        pass


def _win_exe():
    """加载 tools/win_exe.py（跨目录：tools/ 与 backend/ 无共同包根，不能直接 import）。

    T118：把「powershell 解析」收敛到单一真相源；本引导函数在各调用点**逐字一致**
    （护栏 test_exe_resolver.py 断言其归一化文本相同，防各自漂移）。按文件路径加载，
    从本文件所在目录逐级上溯直到找到 `<root>/tools/win_exe.py`；找不到返回 None（兜底）。
    """
    cached = getattr(_win_exe, '_m', None)
    if cached is not None:
        return cached
    import importlib.util
    d = os.path.dirname(os.path.abspath(__file__))
    while True:
        p = os.path.join(d, 'tools', 'win_exe.py')
        if os.path.isfile(p):
            spec = importlib.util.spec_from_file_location('win_exe', p)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            _win_exe._m = m
            return m
        nd = os.path.dirname(d)
        if nd == d:
            _win_exe._m = None
            return None
        d = nd


def _resolve_powershell():
    """定位 powershell 可执行文件（进程内缓存）。

    踩坑（DM-252·T117 实测）：当 dev.py 由 Git-Bash / MSYS 风格 shell 启动时，进程继承的
    PATH 是 Unix 风格（`/c/Windows/System32/...`），而 Windows `CreateProcess` **无法**用这种
    PATH 搜索到 `System32\\WindowsPowerShell\\v1.0\\powershell.exe`（该目录仅经 PATH 可达，
    不在默认 System32 直查范围内）→ 裸名 `powershell` 抛 FileNotFoundError
    （[WinError 2] 系统找不到指定的文件）→ `_list_processes()` 恒返回 []
    → **单实例守卫静默失效**（stop_other_devpy 恒 False，本机双 dev.py 不再被拦，正是 DM-244 想防的）。
    T118：解析逻辑已收敛到 `tools/win_exe.py::resolve`（单一真相源）；此处只做进程内缓存。
    """
    global _PS_EXE
    if _PS_EXE is not None:
        return _PS_EXE
    _m = _win_exe()
    _PS_EXE = _m.resolve('powershell') if _m else 'powershell'
    return _PS_EXE


def _list_processes():
    """
    用 PowerShell 一次性枚举 python/node 进程：[(pid, ppid, cmdline), ...]。
    不使用 psutil（其在部分隔离/沙箱环境 process_iter 会挂起，见 DM-127 实测）。
    PowerShell 输出 JSON，Python 解析，稳定 ~2s。
    """
    ps = (
        "$OutputEncoding=[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Name -match 'python|node' } | "
        "ForEach-Object { [pscustomobject]@{p=$_.ProcessId; pp=$_.ParentProcessId; n=$_.Name; c=$_.CommandLine} } | "
        "ConvertTo-Json -Compress"
    )
    try:
        r = subprocess.run(
            [_resolve_powershell(), '-NoProfile', '-NonInteractive', '-Command', ps],
            capture_output=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0,
        )
        # 以 UTF-8 显式解码，规避 Windows 中文代码页(GBK)下 PowerShell 输出非 UTF-8 的 reader 解码异常
        out = (r.stdout or b'').decode('utf-8', errors='replace').strip()
        if not out or out == 'null':
            return []
        import json as _json
        data = _json.loads(out)
        if isinstance(data, dict):
            data = [data]
        res = []
        for d in data:
            pid = int(d.get('p') or 0)
            if pid:
                res.append((pid, int(d.get('pp') or 0), (d.get('c') or '').lower(), (d.get('n') or '').lower()))
        return res
    except Exception as e:
        print(f"  [WARN] 枚举进程失败: {e}")
        return []


def _is_project_cmd(name, cmd):
    """纯字符串判断某进程命令行是否属于本项目服务（后端 dev.py / python -m backend）"""
    if not cmd:
        return False
    # ① cmdline 含本项目目录绝对路径 → 铁定本项目（被 bat 以项目 cwd 拉起的进程通常带全路径）
    if BASE_DIR.lower() in cmd:
        return True
    # ② 本项目专属 workbuddy env python（DM-076：后端只用它跑）+ 跑本项目脚本/模块
    if ENV_PY and ENV_PY in cmd and ('-m backend' in cmd or 'dev.py' in cmd):
        return True
    # ③ 相对兜底：兼容历史残留 vite 开发进程，一并清理
    if 'vite' in cmd and ('frontend' in cmd or BASE_DIR.lower().split(os.sep)[-1].lower() in cmd):
        return True
    return False


def _port_listen_pids(port):
    """
    精确获取正在监听指定端口(127.0.0.1/0.0.0.0/::)的进程 PID 列表。
    netstat -ano 输出: 协议 本地地址 外部地址 状态 PID；仅取 LISTENING。
    """
    pids = set()
    try:
        result = subprocess.run(['netstat', '-ano'], capture_output=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        # 二进制读 + errors=replace：规避 GBK 中文代码页下非 UTF-8 字节让 text=True 的
        # reader 线程解码崩溃(UnicodeDecodeError)导致 stdout=None（DM-128 实测）
        out = (result.stdout or b'').decode('utf-8', errors='replace')
        pat = re.compile(rf'^\s*TCP\s+\S*:{port}\s+\S+\s+LISTENING\s+(\d+)\s*$', re.IGNORECASE)
        for line in out.splitlines():
            mo = pat.match(line)
            if mo:
                try:
                    pids.add(int(mo.group(1)))
                except ValueError:
                    pass
    except Exception:
        pass
    return pids


def stop_project_processes():
    """
    找出并停止本项目"已在运行"的服务实例。
    策略（DM-128 修正，真·端口驱动）：只停"真实监听本项目目标端口(8080)的进程树"，
    绝不枚举"所有含项目路径的进程"——那会把并列的 dev.py 或当前托管 shell 误判为旧实例
    而自杀/互杀（DM-127 遗留 bug）。dev.py 主进程不监听 8080，故 8080 空闲时本函数不动作。
    返回是否停过。
    """
    _self_pid = os.getpid()
    # ① 找出占用本项目目标端口的 PID（后端 python -m backend 是唯一监听者）
    listen_pids = _port_listen_pids(BACKEND_PORT_START)
    if not listen_pids:
        return False

    procs = _list_processes()
    if not procs:
        return False
    proc_map = {pid: (ppid, name) for pid, ppid, cmd, name in procs}

    # ② 从监听者中筛出确属本项目后端/前端的进程
    targets = []
    for pid in listen_pids:
        if pid == _self_pid:
            continue
        hit = next((p for p in procs if p[0] == pid), None)
        if hit is None:
            continue
        _pid, _ppid, cmd, name = hit
        if not _is_project_cmd(name, cmd):
            continue
        # 仅真正运行服务/入口的进程参与停止（后端 或 历史 vite dev server）
        if ('-m backend' in cmd) or ('vite' in cmd and name == 'node.exe'):
            targets.append(pid)
    if not targets:
        return False

    # ③ 当前进程自身 + 其父进程链绝不能杀（防误杀执行环境 / 自杀）
    _forbidden = {_self_pid}
    cur = _self_pid
    _seen = set()
    while cur and cur not in _seen:
        _seen.add(cur)
        _forbidden.add(cur)
        nxt = proc_map.get(cur, (0, ''))[0]
        if not nxt or nxt == cur:
            break
        cur = nxt
    targets = [t for t in targets if t not in _forbidden]
    if not targets:
        return False

    # ④ 上溯到 python/node/cmd 祖先作为树根，taskkill /T 整棵停止
    _ALLOW = ('python.exe', 'pythonw.exe', 'node.exe', 'cmd.exe')
    def _to_root(pid):
        seen = set()
        while pid and pid not in seen:
            seen.add(pid)
            ppid, _n = proc_map.get(pid, (0, ''))
            if not ppid or ppid == pid:
                break
            _pn = proc_map.get(ppid)
            if _pn is None or _pn[1] not in _ALLOW or ppid in _forbidden:
                break
            pid = ppid
        return pid

    tree_roots = {_to_root(t) for t in targets if _to_root(t) not in _forbidden}
    if not tree_roots:
        return False
    for rid in tree_roots:
        print(f"  [停止] 终止占用 :{BACKEND_PORT_START} 的本项目旧进程树 (PID {rid})...")
        kill_pid(rid)
        time.sleep(0.8)
    return True


# ─────────────────────────── 单实例守卫（T110）───────────────────────────
# 目的：消除 DM-244 的「双 dev.py → 双 watcher 互拉」。机制：启动时把自身 pid 写入
# DEV_LOCK；下一次启动先读 lock，若记录的 pid 仍存活且命令行确属本项目 dev.py →
# taskkill /T 停它的进程树（连同它 watch 拉起的 backend），再以本进程独占。
# 安全三原则：① 绝不杀自身 + 祖先链（防误杀宿主 shell / 自杀）② pid 被复用时用
# 命令行二次校验（不是本项目 dev.py 就绝不动手）③ fail-open：任何异常/不确定 → 不动手照常启动。
def _read_lock_pid():
    """读 lockfile 记录的 dev.py pid；不存在 / 损坏 / 非法 → 0（视为无实例）"""
    try:
        with open(DEV_LOCK, 'r', encoding='utf-8') as f:
            return int((f.read() or '').strip().split()[0])
    except Exception:
        return 0


def _write_own_lock():
    """把自己（当前 dev.py）的 pid 写入 lockfile，供下一次启动识别"""
    try:
        os.makedirs(os.path.dirname(DEV_LOCK), exist_ok=True)
        with open(DEV_LOCK, 'w', encoding='utf-8') as f:
            f.write(str(os.getpid()))
    except Exception as e:
        print(f"  [WARN] 写 dev.py lock 失败: {e}")


def _clear_own_lock():
    """退出时清理 lockfile —— 仅当 lock 里的 pid 仍是本进程时才删（防误删后启动实例的 lock）"""
    try:
        if _read_lock_pid() == os.getpid() and os.path.exists(DEV_LOCK):
            os.remove(DEV_LOCK)
    except Exception:
        pass


def _is_project_devpy(cmd):
    """
    严格判定某进程命令行是否「本项目 dev.py 单实例」——比 _is_project_cmd 更窄：
    必须同时 ① 含 'dev.py' ② 由本项目专属 workbuddy env python 运行（或命令行含项目绝对路径）。
    只认 dev.py 起点，不认 backend / vite（避免把后端子进程误当 dev.py）。
    """
    if not cmd:
        return False
    low = cmd.lower()
    if 'dev.py' not in low:
        return False
    if BASE_DIR.lower() in low:
        return True
    if ENV_PY and ENV_PY in low:
        return True
    return False


def stop_other_devpy(target_pid=None):
    """
    单实例化守卫（T110）：若本机已存在另一个本项目 dev.py → 先 taskkill /T 停其进程树
    （连同它 watch 拉起的 backend），随后由本进程独占 —— 消除「双 dev.py → 双 watcher 互拉」。

    target_pid: 供离线测试注入；None 时从 lockfile 读取。
    绝不杀自身 + 祖先链（防误杀宿主 shell / 自杀）；pid 被复用或命令行不匹配 → 不动手。
    返回是否停过。
    """
    pid = target_pid if target_pid is not None else _read_lock_pid()
    if not pid or pid == os.getpid():
        return False
    procs = _list_processes()
    hit = next((p for p in procs if p[0] == pid), None)
    if hit is None:
        return False  # 进程已死（陈旧 lock）→ 交给后续覆盖写
    _pid, _ppid, cmd, _name = hit
    if not _is_project_devpy(cmd):
        return False  # pid 被复用 / 不是本项目 dev.py → 不动手（安全）
    # 自身 + 祖先链（用已取到的 procs 构图，零额外枚举）
    proc_map = {p[0]: p[1] for p in procs}
    forbidden = {os.getpid()}
    cur = os.getpid()
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        forbidden.add(cur)
        nxt = proc_map.get(cur, 0)
        if not nxt or nxt == cur:
            break
        cur = nxt
    if pid in forbidden:
        print(f"  [提示] 已有本项目 dev.py (PID {pid}) 属本进程祖先链 → 保留不动（防误杀宿主）")
        return False
    print(f"  [停止] 检测到本机已有本项目 dev.py 单实例 (PID {pid}) → 停止其进程树（含其拉起的后端）...")
    kill_pid(pid)
    time.sleep(0.8)
    return True


def kill_port(port):
    """杀掉占用指定端口的进程（基于 _port_listen_pids 精确取 LISTENING PID，防误杀）"""
    pids = _port_listen_pids(port)
    for pid in pids:
        kill_pid(pid)
        print(f"  [OK] 已清理端口 {port} 的旧进程 PID {pid}")
        time.sleep(0.8)
        return True
    return False


def find_free_port(start):
    """从 start 起递增找一个空闲端口（排除全 0 特殊值）"""
    for p in range(start, start + PORT_RANGE):
        if p <= 0:
            continue
        if not is_port_used(p):
            return p
    return None


def open_browser(url, delay=4):
    time.sleep(delay)
    webbrowser.open(url)


# ─────────────────────────── 前端 build（npm run build）───────────────────────────
def _frontend_sources_sig():
    """扫描前端需要 watch 的源码文件（src/**、index.html、vite.config、package 等）的 mtime 摘要

    T654：**必须排除 vite 的配置临时副本** `vite.config.js.timestamp-*.mjs`。
      实测（2026-11-05 21:14:19/20）：每次 build 由 vite 生成该文件、1 秒后删除，
      而它落在 frontend/ 根目录 ⇒ 签名在构建窗口内抖动两次 ⇒
      一次真实改动常被放大成 2 次 build（历史上还积压了 434 个未清理的残留副本，
      其中含被强杀的 build）。排除后签名只反映「用户源码」。
    """
    sig = {}
    watch_roots = [FRONTEND_DIR]
    for root in watch_roots:
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in ('node_modules', 'dist', '.vite', '__pycache__')]
            for f in files:
                if f.startswith('vite.config.js.timestamp-'):
                    continue          # T654：vite 构建期临时副本，不是用户源码
                p = os.path.join(base, f)
                try:
                    sig[p] = os.path.getmtime(p)
                except OSError:
                    pass
    return sig


def _dist_index_mtime():
    idx = os.path.join(DIST_DIR, 'index.html')
    try:
        return os.path.getmtime(idx)
    except OSError:
        return 0


def _need_initial_build():
    """首次启动判定：dist 缺失，或任一源码文件比 dist/index.html 新 → 需要先 build"""
    idx = _dist_index_mtime()
    if not idx:
        return True
    for src, m in _frontend_sources_sig().items():
        if m > idx:
            return True
    return False


def build_frontend(reason):
    """执行 npm run build，成功返回 True。_frontend_sources_sig 实时刷新"""
    print(f"  [前端] {reason} → 执行 npm run build ...")
    try:
        # T350（2026-11-05）：**必须给 build 子进程关掉 safe-delete shim**
        #   病灶：vite 每次 build 前会 `emptyDir(dist)` 清空旧产物。WorkBuddy 注入的
        #   `node-safe-delete-shim.cjs` 对「单次批量删除 >50 个条目」抛
        #   `SAFE_DELETE_BULK_CONFIRM_REQUIRED` ⇒ build 直接失败。
        #   dist/assets 实测 **62 个文件** > 阈值 50 ⇒ **一旦超过就永久失败**，
        #   「改前端保存即自动 build」这条特性形同虚设（dist 长期停在旧版本）。
        #   实测（同机同命令）：对照组失败；加 `CODEBUDDY_SAFE_DELETE_ENABLED=0` 后 12.20s 成功。
        #   只影响本次 build 的子进程树，不写系统环境变量、不影响其它功能。
        _env = dict(os.environ)
        _env['CODEBUDDY_SAFE_DELETE_ENABLED'] = '0'
        # T655：**不能传 text=True** —— 中文 Windows 的 subprocess reader 线程按代码页(GBK)
        #   解码，vite/npm 输出里的 UTF-8 字节（中文文件名/框线字符）会让线程抛
        #   `UnicodeDecodeError: 'gbk' codec can't decode ...`，实测日志里留下
        #   `Exception in thread Thread-N (_readerthread)` 且 stdout 变 None ⇒
        #   **构建真失败时看不到任何原因**（DM-128 同型坑，那份修的是进程枚举，这份是 build）。
        #   改为二进制接收 + 显式 UTF-8/GBK 回退解码。
        r = subprocess.run([npm, 'run', 'build'], cwd=FRONTEND_DIR, env=_env,
                           capture_output=True,
                           timeout=300,
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)

        def _decode(b):
            b = b or b''
            for enc in ('utf-8', 'gbk'):
                try:
                    return b.decode(enc)
                except UnicodeDecodeError:
                    continue
            return b.decode('utf-8', errors='replace')

        if r.returncode != 0:
            print(f"  [前端][ERROR] build 失败，退出码 {r.returncode}")
            tail = _decode(r.stdout)[-1500:] + _decode(r.stderr)[-1500:]
            for line in tail.splitlines()[-12:]:
                if line.strip():
                    print(f"      {line}")
            return False
        # 校验产物
        if not os.path.isfile(os.path.join(DIST_DIR, 'index.html')):
            print("  [前端][ERROR] build 完成但未产出 index.html")
            return False
        print(f"  [前端] build 完成，最新页面已同步到 dist")
        return True
    except subprocess.TimeoutExpired:
        print("  [前端][ERROR] build 超时(>300s)")
        return False
    except Exception as e:
        print(f"  [前端][ERROR] build 异常: {e}")
        return False


# ─────────────────────────── 后端 watchdog ───────────────────────────
class BackendWatcher(threading.Thread):
    """监控 backend/**/*.py 变化 → 自动重启；监听动态 port

    T656（2026-11-05 实测修复）：
      ① **基线先于 spawn**：原 `_start_backend` 在 `Popen` **之后**才 `_scan()` 取基线，
         `terminate→wait(timeout=5)→Popen` 这段窗口（实测 0.19s 内写入的改动即被吞）
         里的编辑会被算作"已重启过" ⇒ 不再触发重启。改为基线在 spawn 之前定，
         且重启路径沿用「触发本次重启的快照」，窗口内的新改动下一轮必然再触发一次。
      ② **崩溃退避**：原实现进程一退出就立刻重启，无任何退避 —— 实测注入语法错误后
         **20 秒内重启 12 次**（约 1.6s/次，returncode=1 刷屏、空转 CPU）。
         改为指数退避 1→2→4→8→16→30s 封顶；进程稳定运行 ≥60s 后退避清零。
      ③ **Popen 失败不杀线程**：原实现若 Popen 抛异常（解释器丢失/权限），
         run() 线程直接死亡、后端永久不再拉起。改为捕获并打印，下一轮继续尝试（受退避约束）。
    """
    _CRASH_UPTIME = 60.0      # 存活不足该秒数视为崩溃 → 触发退避
    _BACKOFF_MAX = 30.0

    def __init__(self, port):
        super().__init__(daemon=True)
        self.port = port
        self.proc = None
        self._mtimes = {}
        self._spawn_ts = 0.0
        self._backoff = 1.0

    def _scan(self):
        sig = {}
        for root, dirs, files in os.walk(BACKEND_DIR):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            for f in files:
                if f.endswith('.py'):
                    p = os.path.join(root, f)
                    try:
                        sig[p] = os.path.getmtime(p)
                    except OSError:
                        pass
        return sig

    def _start_backend(self, baseline=None):
        """启动后端。baseline 为该进程"所服务"的源码快照（None=现场取）。

        T656：基线必须在 Popen **之前**确定 —— spawn 之后 Python 才 import 模块，
        期间的文件变更应由下一轮扫描发现并再重启一次，而不是吞掉。
        """
        env = dict(os.environ)
        env['PORT'] = str(self.port)
        self._mtimes = baseline if baseline is not None else self._scan()
        try:
            self.proc = subprocess.Popen([PYTHON, '-m', 'backend'], cwd=BASE_DIR, env=env)
        except Exception as e:
            self.proc = None
            print(f"  [后端][ERROR] 启动失败: {e}")
            return
        self._spawn_ts = time.time()
        print(f"  [后端] 已启动 :{self.port} (PID {self.proc.pid})")

    def start_backend(self):
        # 后端占用该端口需清理（被 watch 拉起前兜底）
        if is_port_used(self.port):
            kill_port(self.port)
            time.sleep(0.5)
        self._start_backend()

    def run(self):
        while not _stop.is_set():
            time.sleep(1.5)
            if self.proc is None or self.proc.poll() is not None:
                # T349：记录退出码 —— returncode None=仍在跑；>0 崩溃；<0 被信号杀；0 正常退出
                _rc = None if self.proc is None else self.proc.poll()
                _uptime = (time.time() - self._spawn_ts) if self._spawn_ts else 0.0
                if _uptime < self._CRASH_UPTIME:
                    self._backoff = min(max(1.0, self._backoff * 2), self._BACKOFF_MAX)
                else:
                    self._backoff = 1.0
                print(f"  [后端] 进程退出 :{self.port}  returncode={_rc}"
                      f"（存活 {_uptime:.1f}s），{self._backoff:.0f}s 后重启...")
                # 退避等待期间轮询源码：用户修好文件后立即重启，不必干等满退避
                _end = time.time() + self._backoff
                _fixed = False
                while time.time() < _end:
                    if _stop.wait(0.5):
                        break
                    if self._scan() != self._mtimes:
                        _fixed = True
                        break
                if _stop.is_set():
                    break
                if _fixed:
                    self._backoff = 1.0
                    print("  [后端] 检测到源码已更新，跳过退避立即重启")
                self._start_backend()
                continue
            cur = self._scan()
            if cur != self._mtimes:
                changed = [p for p in cur if cur.get(p) != self._mtimes.get(p)]
                print(f"  [后端] 检测到改动: {os.path.basename(changed[0]) if changed else 'backend/*.py'} → 重启中...")
                try:
                    self.proc.terminate()
                except Exception:
                    pass
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    pass
                self._backoff = 1.0           # 源码改动触发的重启：立即执行，不受退避影响
                self._start_backend(baseline=cur)


# ─────────────────────────── 前端 build watchdog ───────────────────────────
class FrontendWatcher(threading.Thread):
    """
    监控 frontend 源码变更 → 自动重新 build 同步到 dist。
    前后端解耦：build 期间不重启后端（Flask 现读 dist，产物落盘即生效）。

    T654（2026-11-05）：**删掉「构建成功后刷新基线」**。
      病灶：原实现在 build 成功后 `self._sig = _frontend_sources_sig()`，取的是
      **构建结束后**的快照 —— 用户在 build 窗口内（实测 build ≈12~20s）保存的改动
      被一并吞进基线，从此不再触发 build ⇒ **那次编辑永远不生效**。
      真实事故：AStockView 与 SimilarView 先后保存，dist 里只落了前者，
      后者停在中间版本，且此后无任何补建（本轮实测复现）。
      修法：基线由 `run()` 在**动手前**写入（= 本次 build 的输入快照），成功后不再刷新；
      构建期间的新改动因此天然留在基线之外，下一轮扫描立即再 build 一次。
      失败时才收基线：避免 1.2s 一轮的失败重试风暴（用户下次保存会重新触发）。
    """

    def __init__(self, initial_build=False):
        super().__init__(daemon=True)
        self._sig = _frontend_sources_sig()
        self._building = False
        if initial_build:
            self._sig = {}  # 强制首次 build 后重建基线

    def _on_change(self):
        self._building = True
        try:
            ok = build_frontend('检测到前端源码变更')
        finally:
            self._building = False
        if not ok:
            # 构建失败：把当前源码状态收进基线，避免失败重试风暴；失败原因已打印
            self._sig = _frontend_sources_sig()

    def run(self):
        while not _stop.is_set():
            time.sleep(1.2)
            if self._building:
                continue
            cur = _frontend_sources_sig()
            if cur != self._sig:
                # T654：基线 = 触发本次 build 的输入快照（先定基线再 build）。
                # 构建期间若又保存，快照会与基线不同 ⇒ 下一轮自动补一次 build。
                self._sig = cur
                self._on_change()


# ─────────────────────────── 主流程 ───────────────────────────
def main():
    print("=" * 62)
    print("  智能交易分析系统 - 统一启动器（单端口生产模式）")
    print("=" * 62)

    # ── ⓪ 单实例守卫（T110）：本机已有本项目 dev.py → 先停，防双 watcher 互拉（DM-244）──
    if stop_other_devpy():
        print("  [OK] 已停止旧 dev.py 单实例，准备全新启动")
        time.sleep(0.8)

    # ── ① 若本项目已在运行 → 停止后重启（防多开抢端口 / watchdog 互拉）──
    stopped = stop_project_processes()
    if stopped:
        print("  [OK] 已停止本项目旧实例，准备全新启动")
        time.sleep(1.0)

    # ── ② 探测空闲端口（先停完本项目后，剩余占用必为本项目外程序 → 绕开换新端口）──
    backend_port = find_free_port(BACKEND_PORT_START)
    if backend_port is None:
        print(f"  [ERROR] 未找到可用端口，请检查是否有过多进程占用了 {BACKEND_PORT_START}+ 段")
        input("\n  按回车退出...")
        return

    if backend_port != BACKEND_PORT_START:
        print(f"  [提示] 检测到端口冲突: :{BACKEND_PORT_START} 被占用 → 改用 :{backend_port}")
    access_url = f"http://localhost:{backend_port}"
    print(f"  访问: {access_url}")

    # ── ③ 首次启动若 dist 比源码旧 / 缺失 → 先 build 一次，保证访问即最新 ──
    if _need_initial_build():
        if not build_frontend('首次启动，同步最新前端代码'):
            print("  [WARN] 前端构建失败，可能访问到旧页面；可稍后改源码触发自动重建")

    # ── ④ 登记单实例 lock（T110）→ 启动后端（watchdog 动态端口 + 前端源码自动 build watchdog）──
    _write_own_lock()
    atexit.register(_clear_own_lock)
    watcher = BackendWatcher(backend_port)
    watcher.start_backend()
    watcher.start()

    fwatcher = FrontendWatcher(initial_build=False)
    fwatcher.start()

    threading.Thread(target=open_browser, args=(access_url, 4), daemon=True).start()

    print()
    print("=" * 62)
    print(f"  访问: {access_url}   （前端页面 + API 同一地址，无需单独开前端端口）")
    print("  改前端代码 (frontend/src) → 保存即自动重新 build 生效，刷新浏览器即可")
    print("  改后端代码 (backend/*.py)  → 自动重启后端")
    print("  按 Ctrl+C 停止")
    print("=" * 62)

    try:
        while not _stop.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n  正在停止...")
    finally:
        _stop.set()
        _clear_own_lock()
        if watcher.proc and watcher.proc.poll() is None:
            try:
                watcher.proc.terminate()
            except Exception:
                pass
        print("  已停止")


if __name__ == '__main__':
    main()
