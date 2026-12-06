# -*- coding: utf-8 -*-
"""MCP 服务管理路由（/api/mcp/*）

本地单机用途：把客户端侧的 MCP 状态暴露给前端页面显示。
数据源（实测确认，全部在 ~/.workbuddy/ 下）：
  mcp.json             — server 定义（command/args/env）
  mcp-approvals.json   — 信任状态，key 格式 `<配置hash>::<server名>` → 时间戳
  mcp-tool-list.json   — 客户端缓存的工具清单，entries[<hash>] = [{name, description}]

客户端专属目录用 CODEBUDDY_CONFIG_DIR 兜底（本机实测指向 ~/.workbuddy）。
"""
import json
import os
import time
from flask import Blueprint, jsonify

bp = Blueprint('mcp_admin', __name__)

WB_DIR = os.environ.get('CODEBUDDY_CONFIG_DIR') or os.path.expanduser('~/.workbuddy')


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

MCP_JSON = os.path.join(WB_DIR, 'mcp.json')
APPROVALS_JSON = os.path.join(WB_DIR, 'mcp-approvals.json')
TOOL_LIST_JSON = os.path.join(WB_DIR, 'mcp-tool-list.json')

# 本项目 MCP server 的路径特征——用于在客户端缓存里定位对应条目。
# 客户端把工具清单按 server 配置哈希做 key 索引，而哈希算法未公开（实测 9 种
# 拼接方式都不匹配），所以这里改用「内容特征」匹配：清单里含本项目独有的工具名。
_OWNED_TOOL = 'stock_kline'
_OWNED_SERVER = 'stock-analysis'


def _read_json(path, default):
    """读 JSON 文件。文件不存在或损坏都返回默认值，不抛异常——
    管理页在文件暂时被占用/写入中时不应整页 500。"""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def _file_mtime(path):
    try:
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(os.path.getmtime(path)))
    except OSError:
        return ''


def _approval_map():
    """返回 {server名: 批准时间戳}。

    key 形如 `<64位hex>::<server名>`，按最后一个 '::' 切分——
    hash 部分的算法未公开，但 server 名在末尾是确定的，按后缀匹配即可。
    """
    raw = _read_json(APPROVALS_JSON, {})
    out = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if '::' not in k:
                continue
            _, _, name = k.rpartition('::')
            if name:
                out[name] = v
    return out


def _tool_lists():
    """返回 {配置hash: [工具名, ...]}。

    entries 的 key 是配置哈希，value 是 [{name, description}] 列表。
    这里同时返回原始工具数组，供前端展示描述。
    """
    raw = _read_json(TOOL_LIST_JSON, {})
    entries = raw.get('entries', {}) if isinstance(raw, dict) else {}
    out = {}
    if isinstance(entries, dict):
        for h, tools in entries.items():
            if isinstance(tools, list):
                out[h] = tools
    return out


def _find_own_tools():
    """定位本项目 server 在客户端缓存里登记的工具清单。

    按内容特征匹配（含本项目独有工具名 stock_kline）。
    找不到返回 None——可能是客户端还没缓存，或配置改过。
    """
    for h, tools in _tool_lists().items():
        names = [t.get('name', '') for t in tools if isinstance(t, dict)]
        if _OWNED_TOOL in names:
            return h, tools
    return None, None


# T345（2026-11-05）：进程探测结果缓存
#   病灶：`_is_running()` 每次调用都 `subprocess.run([powershell, Get-CimInstance Win32_Process ...])`，
#   PowerShell 冷启动 + WMI 全表扫描实测 **5.8 秒**（同一时刻其它接口均为 0.01~1.2s）。
#   MCP 管理页一打开就卡 6 秒，且这 6 秒占着一个 Flask 工作线程 + 一份 CPU。
#   修法：结果缓存 15 秒（管理页「刷新」在 15 秒内拿到的是同一次探测，可接受；
#   想强制重查可加 `?fresh=1`，见 api_mcp_status）。
_IS_RUNNING_CACHE = {'v': None, 'ts': 0.0}
# T676：15s → 300s。实测 15s 窗口意味着「每隔 15 秒后的首个请求」都要重跑 10s WMI
#   （时间线实测：21.7s 时 10.42s、57.5s 时又 9.83s）。进程状态五分钟内极少变化，
#   管理页「刷新」用 ?fresh=1 强制重查，不受此 TTL 影响。
_IS_RUNNING_TTL = 300.0


def _is_running(force=False):
    """检测 MCP server 进程是否在跑。

    T345：结果缓存 15 秒（force=True 跳过缓存）。原每次请求都起 PowerShell，
    实测 5.8 秒/次。
    """
    import time as _t
    if not force and _t.time() - _IS_RUNNING_CACHE['ts'] < _IS_RUNNING_TTL:
        return _IS_RUNNING_CACHE['v']

    # 用 PowerShell Get-CimInstance 查命令行（wmic 在新版 Windows 已移除，实测 FileNotFoundError）。
    # 进程识别不到时返回 None（未知）而非 False —— 管理页要区分「确定没跑」和「查不到」。
    # 注意：必须 capture_output 拿 bytes 再逐级解码，text=True 遇中文系统 GBK 会炸
    # （本机既有坑，见 rules/代码正确性-环境坑与检查命令.md 2.2）。
    import subprocess
    ps = ('Get-CimInstance Win32_Process -Filter "Name=\'python.exe\'" '
          '| Select-Object -ExpandProperty CommandLine')
    # DM-252·T117：MSYS/Git-Bash 启动的进程 PATH 为 Unix 风格（/c/Windows/...），
    # Windows CreateProcess 搜不到 System32\WindowsPowerShell\v1.0\powershell.exe
    # → 裸名 'powershell' 抛 FileNotFoundError → 本函数恒返回 None（管理页永远"未知"）。
    # T118：解析逻辑已收敛到 tools/win_exe.py::resolve（单一真相源）。
    _m = _win_exe()
    ps_exe = _m.resolve('powershell') if _m else 'powershell'
    try:
        r = subprocess.run(
            [ps_exe, '-NoProfile', '-Command', ps],
            capture_output=True, timeout=20,
        )
    except Exception:
        return None
    for enc in ('utf-8', 'gbk', 'cp936', 'latin-1'):
        try:
            txt = r.stdout.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        return None
    if 'mcp_server.py' in txt:
        _IS_RUNNING_CACHE['v'] = True
        _IS_RUNNING_CACHE['ts'] = _t.time()
        return True
    # 查不到对应命令行：区分「确实没有 MCP 进程」与「查询本身失败」
    _val = False if r.returncode == 0 else None
    _IS_RUNNING_CACHE['v'] = _val
    _IS_RUNNING_CACHE['ts'] = _t.time()
    return _val


def _fmt_ts(ts):
    """毫秒时间戳 → 'YYYY-MM-DD HH:MM:SS'。

    客户端写的是 Date.now() 量级的毫秒值（实测 1791473023883 = 13 位），
    直接喂 time.localtime() 会因超出平台范围抛 OSError: [Errno 22]。
    这类值必须先 /1000；并对异常值兜底返回空串，不让管理页整页 500。
    """
    try:
        sec = int(ts) / 1000.0
        if sec > 4_102_444_800:      # 超过 2100 年，视为异常值
            return ''
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(sec))
    except (TypeError, ValueError, OSError, OverflowError):
        return ''


@bp.route('/api/mcp/status')
def api_mcp_status():
    """MCP 总览：配置 + 信任状态 + 工具数 + 进程状态 + 自检结果。

    T345：`?fresh=1` 强制重查进程状态（跳过 15 秒缓存）——管理页「刷新」按钮用。
    """
    from flask import request as _rq
    _fresh = (_rq.args.get('fresh') or '') in ('1', 'true', 'yes')
    cfg = _read_json(MCP_JSON, {})
    servers = cfg.get('mcpServers', {}) if isinstance(cfg, dict) else {}
    approvals = _approval_map()
    owned_hash, owned_tools = _find_own_tools()

    srv = servers.get(_OWNED_SERVER)
    approved_at = approvals.get(_OWNED_SERVER)

    tool_names = [t.get('name', '') for t in (owned_tools or []) if isinstance(t, dict)]

    return jsonify({
        'wb_dir': WB_DIR,
        'config_path': MCP_JSON,
        'config_exists': os.path.isfile(MCP_JSON),
        'config_updated': _file_mtime(MCP_JSON),
        'server_count': len(servers),
        'servers': [
            {
                'name': name,
                'command': (v or {}).get('command', ''),
                'args': (v or {}).get('args', []),
                'env_keys': list(((v or {}).get('env') or {}).keys()),
                'approved': name in approvals,
                'approved_at': _fmt_ts(approved_at),
                'is_current': name == _OWNED_SERVER,
            }
            for name, v in servers.items()
        ],
        'current': {
            'name': _OWNED_SERVER,
            'defined': srv is not None,
            'approved': _OWNED_SERVER in approvals,
            'tool_count': len(tool_names),
            'tools_cached': owned_tools is not None,
            'tool_cache_key': (owned_hash or '')[:16],
            'tools': tool_names,
            'approvals_file_exists': os.path.isfile(APPROVALS_JSON),
            'tool_list_file_exists': os.path.isfile(TOOL_LIST_JSON),
            'tool_list_updated': _file_mtime(TOOL_LIST_JSON),
            'process_running': _is_running(_fresh),   # T345：?fresh=1 强制重查
        },
    })


@bp.route('/api/mcp/tools')
def api_mcp_tools():
    """本项目 MCP 的完整工具清单（含描述），供页面分组展示。"""
    _, tools = _find_own_tools()
    if tools is None:
        return jsonify({
            'error': '客户端尚未缓存该 MCP 的工具清单。在连接器里信任 stock-analysis 后重开会话即可生成',
            'tools': [],
        }), 404
    out = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        name = t.get('name', '')
        desc = (t.get('description') or '').strip()
        out.append({
            'name': name,
            'description': desc.split('\n')[0],
            'group': _guess_group(name),
        })
    return jsonify({'count': len(out), 'tools': out})


def _guess_group(name):
    """按工具名前缀推断分组——与 mcp_server.py 的章节划分一致。"""
    table = [
        (('system_',), '系统'),
        (('stock_', 'market_', 'chan_'), '行情与K线'),
        (('strategy_', 'multi_space_'), '策略'),
        (('selection_',), '选股'),
        (('favorites_',), '自选股'),
        (('ai_', 'analysis_'), 'AI 分析'),
        (('backtest_',), '回测'),
        (('trading_', 'monitor_', 'news_'), '交易与监控'),
    ]
    for prefixes, label in table:
        if name.startswith(prefixes):
            return label
    return '其他'


# ── T675：启动后台预热进程探测 ─────────────────────────────────────────────
# 病灶（2026-11-06 实测）：`_is_running()` 首次调用要起 PowerShell 做 WMI 全表扫描，**5.8s**；
#   T345 已有 15s 结果缓存，但**进程重启后第一条请求仍要付这 5.8s** ⇒ MCP 页首访实测 15.7s
#   才渲染（status 9~10s + tools）。这里在启动 15s 后后台预热一次，把成本移出请求路径。
def _prewarm_mcp_status():
    import threading as _th
    import time as _t

    def _run():
        _t.sleep(8)   # T676：15→8s，让首访（约 20s 后）已命中预热结果
        try:
            _is_running(force=True)
        except Exception:
            pass

    _th.Thread(target=_run, daemon=True, name='mcp-status-prewarm').start()


_prewarm_mcp_status()
