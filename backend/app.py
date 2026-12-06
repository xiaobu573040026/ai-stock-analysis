import sys
import os
import json
import time
import logging
import traceback
from datetime import datetime
from flask import Flask, send_from_directory, request, g, jsonify
from flask_cors import CORS
from flask.json.provider import DefaultJSONProvider

# 结构化日志配置（控制台 + 文件轮转）
from .logging_config import setup_logging
setup_logging(log_dir=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs'))

log = logging.getLogger('stock-app')

# 构建版本号：每次后端启动记录时间戳，前端比对发现不同则自动刷新，杜绝旧缓存
BUILD_VERSION = time.strftime('%Y%m%d%H%M%S')

# T707（2026-11-21）：进程启动时刻（epoch 秒）。给启动器判断「后端代码是否在进程启动后被改过」用 ——
#   原来 /api/health 的 version 取的是 **前端 dist 的 mtime**，完全反映不了后端是否重启过，
#   导致「改了 backend/*.py 再启动，启动器复用旧进程 → 改动没生效却看不出来」（本轮实测踩到）。
PROCESS_START_TS = time.time()


def dist_version():
    """T700（2026-11-21）：版本号优先取 dist/index.html 的 mtime。

    病灶（本轮实证）：BUILD_VERSION 只在**后端进程启动**时生成 ⇒ 用户改前端/我重新 build 之后
    后端进程没重启，版本号不变，App.vue 的 checkVersion 就永远认为「没更新」，
    已打开的页面继续跑旧 JS —— 用户看到的现象就是「你说修好了，我这里还是没变」。
    修法：/api/health 的 version 改为 dist/index.html 的 mtime（秒级），
    每次 npm run build 都会改变它 ⇒ 所有开着的页面在 60s 内（或切回标签页时）自动刷新。
    取不到 dist 时回退到进程启动时间。
    """
    try:
        p = os.path.join(BASE_DIR, 'frontend', 'dist', 'index.html')
        return time.strftime('%Y%m%d%H%M%S', time.localtime(os.path.getmtime(p)))
    except OSError:
        return BUILD_VERSION

# 日志分隔线
LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT_DIR = os.path.dirname(BASE_DIR)

DIST_DIR = os.path.join(BASE_DIR, 'frontend', 'dist')

# DM-862（2026-12-06）：前端尚未构建时的可读指引页。
# 病灶：干净克隆仓库后直接 `python -m backend`，访问 / 会走到 send_from_directory(DIST_DIR, 'index.html')
#   → dist 不存在 → Flask 抛 404，浏览器只看到 "Not Found" 纯文本，无从判断是「服务没起」还是「前端没构建」。
# 修法：dist/index.html 缺失时返回一段 HTML 指引（含三条可选路径与端口提示），状态码仍是 200，
#   但页面上明确写出「前端未构建」。只在 dist 缺失时生效，正常环境行为不变。
_FRONTEND_MISSING_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 股票分析系统 · 前端尚未构建</title>
<style>
 body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
      background:#0f1420;color:#e6edf7;font:15px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
 .box{max-width:720px;padding:36px 40px;background:#161c2b;border:1px solid #263143;border-radius:14px}
 h1{margin:0 0 6px;font-size:20px}
 .sub{color:#8b98ad;margin:0 0 22px;font-size:13px}
 code{background:#0b1018;border:1px solid #263143;border-radius:6px;padding:2px 7px;
      font-family:ui-monospace,Consolas,monospace;font-size:13px;color:#8fd0ff}
 pre{background:#0b1018;border:1px solid #263143;border-radius:8px;padding:14px 16px;overflow:auto}
 .ok{color:#5fd08a} .warn{color:#f0b849}
 ol{padding-left:22px} li{margin:8px 0}
</style></head><body><div class="box">
<h1>后端已启动，但前端还没构建</h1>
<p class="sub">AI Stock Analysis · 这是干净安装后的正常状态，不是报错</p>
<p>后端服务正常（<code>/api/health</code> 可访问），只是 <code>frontend/dist</code> 不存在，
所以没有可以返回的网页。</p>
<ol>
  <li><b>Windows 一键</b>：双击 <code>启动.bat</code>，它会自动装依赖并构建前端。</li>
  <li><b>手动</b>：<pre>cd frontend
npm install
npm run build
cd ..
python -m backend</pre></li>
  <li><b>Docker</b>：<pre>docker compose up -d</pre></li>
</ol>
<p class="ok">构建完成后刷新本页即可。</p>
<p class="warn">提示：构建过程约需 1–3 分钟（首次要下载 npm 依赖）。</p>
</div></body></html>"""


def _frontend_missing_response():
    """dist 缺失时的 HTML 指引（DM-862）。"""
    from flask import Response
    return Response(_FRONTEND_MISSING_PAGE, status=200,
                    mimetype='text/html; charset=utf-8')


app = Flask(__name__, static_folder=None)
# DM-115: 请求体上限 16MB（防大 JSON 打爆内存；默认无限制是隐患）
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
CORS(app, resources={r"/api/*": {"origins": ["http://localhost:*", "http://127.0.0.1:*"]}})

# ── API 认证中间件（token-based，防止本地其他进程未授权访问） ──
from .auth.middleware import setup_auth, API_TOKEN
setup_auth(app)

class NpJSONProvider(DefaultJSONProvider):
    """Flask 2.3+ 的 JSON 序列化必须通过 JSONProvider 子类实现。

    DM-122：原写法 `app.json.encoder = NpEncoder` 在 Flask 2.3+ 已失效——
    app.json 是 DefaultJSONProvider 实例，赋值 encoder 只是给它加了个无人读取的属性，
    numpy 类型仍会直接抛 TypeError（实测 np.int64 / np.ndarray 均失败），
    datetime 也退回 HTTP 日期格式而非此处期望的 ISO。
    改为覆盖 default() 后，恢复原 NpEncoder 的全部行为。
    """

    @staticmethod
    def default(obj):
        import numpy as np
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        # np.bool_ 不是 np.integer 的子类，原 NpEncoder 同样漏判 → 补全
        if isinstance(obj, np.bool_):
            return bool(obj)
        if isinstance(obj, datetime):
            return obj.isoformat()
        return DefaultJSONProvider.default(obj)


app.json = NpJSONProvider(app)
app.json.ensure_ascii = False  # 中文不转义：大响应序列化提速（K线 700KB JSON 关键优化）

# ── 响应 gzip 压缩（性能优化：700KB K线响应 → ~100KB，传输与浏览器加载提速） ──
import gzip as _gzip

@app.after_request
def after_request_compress(response):
    # 仅压缩文本类且体积 >1KB 的响应；SSE 流（text/event-stream）不压缩
    if (response.status_code < 400
            and response.mimetype in ('application/json', 'text/html', 'text/css', 'application/javascript')
            and not response.headers.get('Content-Encoding')  # 已压缩（预压缩缓存）不重复压
            and request.headers.get('Accept-Encoding', '').find('gzip') >= 0):
        try:
            data = response.get_data()
            if len(data) > 1024:
                gz = _gzip.compress(data, 6)
                if len(gz) < len(data):
                    response.set_data(gz)
                    response.headers['Content-Encoding'] = 'gzip'
                    response.headers['Content-Length'] = str(len(gz))
        except Exception:
            pass
    return response

# 请求计时中间件（结构化日志，含状态码分级与慢请求告警）
from .middleware import setup_request_logging
setup_request_logging(app)

@app.teardown_request
def teardown_request(exc):
    if exc:
        log.error(f"⚠ [请求异常] {type(exc).__name__}: {exc}")
        traceback.print_exc()

# ── 初始化 SQLite 数据库 ──
from .database.connection import init_db
init_db()
log.info(f"SQLite 数据库已初始化: data/stock_analysis.db")

# 启动时清理过期数据（T2.3 / T2.6）
from .database.cleanup import run_startup_cleanup
run_startup_cleanup()

from .routes.stock_data import bp as stock_bp
from .routes.stock_kline import bp as stock_kline_bp
from .routes.stock_backtest import bp as stock_backtest_bp
from .routes.analysis import bp as analysis_bp
from .routes.selection import bp as selection_bp
from .routes.similar import bp as similar_bp
from .routes.favorites import bp as favorites_bp
from .routes.trading import bp as trading_bp
from .routes.ai_config import bp as ai_config_bp
from .routes.strategy import bp as strategy_bp
from .routes.market import bp as market_bp
from .routes.sessions import bp as sessions_bp
from .routes.news import bp as news_bp
from .routes.usage import bp as usage_bp
from .routes.pet import bp as pet_bp
from .routes.monitor import bp as monitor_bp
from .routes.backtest import bp as backtest_bp
from .routes.docs import bp as docs_bp
from .routes.perf import bp as perf_bp
from .routes.mcp_admin import bp as mcp_admin_bp
from .routes.evolve_api import bp as evolve_bp
from .routes.commodity import bp as commodity_bp

@app.route('/api/health')
def health_check():
    # 构建版本号（后端启动时的时间戳），前端比对发现不同则自动刷新，杜绝旧缓存
    # auth_token：前端 ensureAuth() 从此接口获取认证 token。必须内联返回——
    # 原 middleware 包装器依赖 app.view_functions 已注册 health_check，但 setup_auth
    # 在第49行早于本路由注册（127行）执行，导致包装器拿不到函数、health 无 token、
    # 前端拿不到 token、全站 /api/ 请求 401。根因修复：token 直接在此返回，不再依赖注册时机。
    return jsonify({'status': 'ok', 'version': dist_version(), 'auth_token': API_TOKEN,
                    'started_at': round(PROCESS_START_TS, 3)})

app.register_blueprint(stock_bp)
app.register_blueprint(stock_kline_bp)
app.register_blueprint(stock_backtest_bp)
app.register_blueprint(analysis_bp)
app.register_blueprint(selection_bp)
app.register_blueprint(similar_bp)
app.register_blueprint(favorites_bp)
app.register_blueprint(trading_bp)
app.register_blueprint(ai_config_bp)
app.register_blueprint(strategy_bp)
app.register_blueprint(market_bp)
app.register_blueprint(sessions_bp)
app.register_blueprint(news_bp)
app.register_blueprint(usage_bp)
app.register_blueprint(pet_bp)
app.register_blueprint(monitor_bp)
app.register_blueprint(backtest_bp)
app.register_blueprint(docs_bp)
app.register_blueprint(perf_bp)
app.register_blueprint(mcp_admin_bp)
app.register_blueprint(evolve_bp)
app.register_blueprint(commodity_bp)

# DM-099：全局异常兜底——API 未捕获异常返回 JSON（原实现返回 HTML 500，
# 前端 fetch 拿不到 error 字段，只能显示"请求失败"；HTTPException 保持默认行为）
from werkzeug.exceptions import HTTPException


@app.errorhandler(Exception)
def _handle_uncaught_exception(e):
    if isinstance(e, HTTPException):
        return e  # 404/405/400 等交给 Flask 默认处理
    log.error(f"[App] 未捕获异常: {type(e).__name__}: {e}", exc_info=True)
    try:
        return jsonify({'error': f'服务器内部错误: {str(e)[:200]}'}), 500
    except Exception:
        return 'Internal Server Error', 500

log.info("=" * 60)
log.info("  系统启动 - 智能交易分析系统 v5.0")
log.info("=" * 60)
# DM-119：不再打印完整 token 到日志（原 f"API 认证 Token: {API_TOKEN}" 落盘泄露；token 仍在 data/.auth_token，前端经 /api/health 获取）
log.info("  API 认证 Token: 已启用（见 data/.auth_token，前端经 /api/health 自动获取）")
# T200：启动期 AI 凭据自检 —— 只判「env: 键取不到（空）」（取到了但上游不认需真网络，
# 见 tools/research/t200_ai_key_probe.py）。把「换 provider 忘了加 env 键」这类问题
# 在启动日志里直接点名，而不是等用户点 AI 分析才看到一句无指向的「API Key 无效」。
try:
    from .services.ai_config_manager import check_env_keys
    _ok_keys, _key_problems = check_env_keys()
    if not _ok_keys:
        log.warning(f"  ⚠ AI 凭据自检发现 {len(_key_problems)} 个问题（详见上方 [AIConfig] 行）——AI 功能可能不可用")
except Exception as _e:                                            # noqa: BLE001
    log.warning(f"  AI 凭据自检跳过: {type(_e).__name__}: {_e}")
log.info("已注册路由:")
for rule in sorted(app.url_map.iter_rules(), key=lambda r: r.rule):
    if rule.rule.startswith('/api'):
        methods = rule.methods - {'OPTIONS', 'HEAD'}
        log.info(f"  {methods} {rule.rule}")

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def catch_all(path):
    if path.startswith('api/'):
        # 2026-10-09（待办 T-10）：GET 打 POST-only 路由原返回 404，
        # 「接口不存在」与「方法写错」无法区分（实测 GET /api/strategy/score → 404）。
        # 这里探测该路径是否注册了其它方法：有则回 405 + Allow 头，指明正确的调用方式。
        full = '/' + path
        try:
            allow = set()
            for rule in app.url_map.iter_rules():
                if rule.rule == full:
                    allow |= (rule.methods or set())
            allow -= {'HEAD', 'OPTIONS'}
            if allow and request.method not in allow:
                resp = jsonify({
                    'error': f'方法不允许：{request.method} {full}',
                    'allowed': sorted(allow),
                    'hint': f'该接口需用 {"/".join(sorted(allow))} 调用',
                })
                resp.status_code = 405
                resp.headers['Allow'] = ', '.join(sorted(allow))
                return resp
        except Exception:
            pass
        return jsonify({'error': 'Not found'}), 404
    if path:
        file_path = os.path.realpath(os.path.join(DIST_DIR, path))
        if not file_path.startswith(os.path.realpath(DIST_DIR)):
            return jsonify({'error': 'Forbidden'}), 403
        if os.path.isfile(file_path):
            resp = send_from_directory(DIST_DIR, path)
            # 字体 MIME 修正（历史教训：woff2/ttf 未注册时 Flask 回退
            # application/octet-stream → 浏览器拒载字体 → 所有图标显示为方框）
            if path.endswith('.woff2'):
                resp.headers['Content-Type'] = 'font/woff2'
            elif path.endswith('.woff'):
                resp.headers['Content-Type'] = 'font/woff'
            elif path.endswith('.ttf'):
                resp.headers['Content-Type'] = 'font/ttf'
            # 带 hash 的构建产物长缓存（vite 文件名含 hash，内容变了文件名就变）
            if path.startswith('assets/'):
                resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
            else:
                resp.headers['Cache-Control'] = 'no-cache'
            return resp
    # DM-862：dist/index.html 不存在时给可读指引，而不是 Flask 默认 404 纯文本
    if not os.path.isfile(os.path.join(DIST_DIR, 'index.html')):
        return _frontend_missing_response()
    resp = send_from_directory(DIST_DIR, 'index.html')
    # DM-111：no-store 彻底禁止缓存 index.html——no-cache 仍可能被浏览器本地缓存复用的
    # 陈旧页面（用户反复遇到"改了半天没效果"的根因），no-store 每次强制拉最新构建
    resp.headers['Cache-Control'] = 'no-store'
    return resp


# ── T339（2026-11-05）：全局活跃检测 —— 任何 /api/ 请求都算「用户在用」──
# 病灶：`_touch_api_time()` 原来只在 selection 的 2 个接口里调，其他页面请求不记录，
#   导致 `_system_idle()` 永远返回 True ⇒ 后台缓存以为「没人用」，24 小时不停跑，
#   把交互请求的 sina 连接和 GIL 全占了（实测 kline 21.7s / favorites 45~60s 超时）。
# 修复：全局 before_request 记录；缓存任务每只之前查 `_system_idle()`，忙就等。
@app.before_request
def _t339_mark_activity():
    try:
        if request.path.startswith('/api/'):
            from .routes.selection import _touch_api_time
            _touch_api_time()
    except Exception:
        pass


# ── T336（2026-11-05）：系统启动即触发一次缓存自检（不依赖首个请求）──
# 判交易日 → 扫全市场缓存健康度 → 缺失/残缺全量重建、落后增量更新。
# 用 WERKZEUG_RUN_MAIN 去重：dev reloader 的父进程不执行，只在真正跑 app 的进程里起线程。
if os.environ.get('WERKZEUG_RUN_MAIN') == 'true' or 'WERKZEUG_RUN_MAIN' not in os.environ:
    def _boot_cache_check():
        import time as _t
        _t.sleep(6)                     # 等 Flask 就绪 + 线程池初始化，避免和启动请求抢资源
        try:
            from .routes.selection import ensure_auto_cache
            ensure_auto_cache()
            app.logger.info('[启动检查] 已触发缓存自检（交易日判断 → 全量补缺 / 增量补落后）')
        except Exception as _e:
            try:
                app.logger.warning(f'[启动检查] 触发失败: {str(_e)[:100]}')
            except Exception:
                pass
    import threading as _th
    _th.Thread(target=_boot_cache_check, daemon=True, name='boot-cache').start()

    # ── DM-888（2026-12-07）：商品行情冷启动预热 ──
    # 实测（重启后连测）：`?lite=1` 3.8~4.0s（首屏用这个，CommodityView.vue:463），
    # 完整版（补 spark，:442）15.2s，进程内第一次调用更慢（24.0s，含数据源连接建立）。
    # 所以预热必须**按前端真实调用顺序**来：先 lite（首屏），隔 3s 再完整版（后台补 spark）。
    # 启动 25s 后跑（错开 boot-cache 的 6s），避免同时打数据源。
    def _boot_commodity_warm():
        import time as _t
        _t.sleep(25)
        _hdr = {'Authorization': 'Bearer ' + API_TOKEN}
        for _url, _label in (('/api/commodity/list?lite=1', 'lite'), ('/api/commodity/list', 'full')):
            try:
                _t0 = _t.time()
                with app.test_client() as _c:
                    _r = _c.get(_url, headers=_hdr)
                app.logger.info(f'[预热] {_label} 状态码 {_r.status_code} 耗时 {_t.time() - _t0:.1f}s')
            except Exception as _e:
                try:
                    app.logger.warning(f'[预热] {_label} 预热失败: {type(_e).__name__}: {str(_e)[:100]}')
                except Exception:
                    pass
            _t.sleep(3)
    _th.Thread(target=_boot_commodity_warm, daemon=True, name='boot-commodity').start()
