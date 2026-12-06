import sys

# DM-858：Windows 控制台默认 cp936，print 含 U+2713 / U+26A0 等符号会抛 UnicodeEncodeError，
#   崩在提示本身（用户只看到 Traceback）。这里**不改 encoding**（改成 utf-8 会在 GBK 控制台
#   把中文打成乱码），只把无法编码的字符降级成 '?'，保证提示能打印出来。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors='replace')
    except (AttributeError, ValueError):
        pass
import os

from backend.app import app

if __name__ == '__main__':
    # DM-127：端口参数化——PORT 环境变量（默认 8080）。
    # 统一启动器 dev.py 在端口冲突时会探测空闲端口并注入 PORT，实现"端口被占→自动换新端口启动"。
    PORT = int(os.environ.get('PORT', '8080') or '8080')
    print("=" * 50)
    print("  智能交易分析系统 Web版 v5.0")
    print(f"  访问: http://localhost:{PORT}")
    print("=" * 50)
    # ── 双栈监听（IPv4 + IPv6）──
    # 根因修复（2026-08-17 DM-035）：浏览器访问 localhost 优先试 IPv6(::1)，
    # 原 0.0.0.0 只绑 IPv4 → ::1 连接失败/超时 → 前端全部 API 挂起 → 图表空白。
    # Windows Python 默认 IPV6_V6ONLY=1，必须显式 V6ONLY=0 实现双栈。
    try:
        import socket as _sock
        import threading as _th
        from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

        class _DualStackServer(ThreadedWSGIServer):
            def server_bind(self):
                self.socket = _sock.socket(_sock.AF_INET6, _sock.SOCK_STREAM)
                self.socket.setsockopt(_sock.IPPROTO_IPV6, _sock.IPV6_V6ONLY, 0)
                self.socket.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
                self.socket.bind(self.server_address)
                self.socket.listen(self.request_queue_size)

        # DM-121：BIND_HOST 环境变量——本地默认回环双监听（安全，DM-119）；Docker 容器内设
        # BIND_HOST=0.0.0.0 让端口映射可达（回环绑定会拒收宿主转发到容器 bridge IP 的连接，Docker 部署不可访问）
        _bind = os.environ.get('BIND_HOST', '').strip() or '::1'
        if _bind == '::1':
            # DM-119：实测 bind('::1') 不接收 127.0.0.1 的 IPv4 连接（映射地址不同），单 ::1 会丢 IPv4 访问
            print(f"回环监听 127.0.0.1:{PORT} + [::1]:{PORT} (仅本机)")
            _srv_v6 = _DualStackServer('::1', PORT, app, handler=WSGIRequestHandler)
            _srv_v6.daemon_threads = True
            _th.Thread(target=_srv_v6.serve_forever, daemon=True, name='http-v6').start()
            # M45/DM-407：werkzeug 3.x 的 ThreadedWSGIServer 签名是 (host, port, app, …)，
            # 原写法 `ThreadedWSGIServer(('127.0.0.1', PORT), app, handler=…)` 把元组当 host
            # → `BaseWSGIServer.__init__() missing 1 required positional argument: 'app'`
            # （TypeError）→ 每次都落进下方 except → 打印「监听失败，回退」再靠 app.run 兜底
            # （功能侥幸可用，但启动日志有一条每日可见的误导性报错，且 IPv4 实际走的是 Flask
            #  开发服务器而非这里的 ThreadedWSGIServer）。修正为位置参数 host/port/app。
            _srv_v4 = ThreadedWSGIServer('127.0.0.1', PORT, app, handler=WSGIRequestHandler)
            _srv_v4.daemon_threads = True
            _srv_v4.serve_forever()
        else:
            print(f"监听 {_bind}:{PORT} (BIND_HOST={_bind})")
            # M45/DM-407：同上——原 `(('_bind', PORT), app, ...)` 元组当 host → TypeError
            # → 落进 except → app.run('127.0.0.1') 只绑回环 ⇒ **BIND_HOST=0.0.0.0 的 Docker 部署
            # 端口映射全不可达**（容器外访问失败）。修正为位置参数 host/port/app。
            _srv = ThreadedWSGIServer(_bind, PORT, app, handler=WSGIRequestHandler)
            _srv.daemon_threads = True
            _srv.serve_forever()
    except OSError as e:
        if '10048' in str(e) or 'address already in use' in str(e).lower():
            print(f"\n[X] 端口 {PORT} 已被占用！请先关闭占用进程：")
            print(f"   netstat -ano | findstr :{PORT}")
            print(f"   然后 taskkill /F /PID <占用的PID>")
            sys.exit(1)  # DM-121：端口占用必须非零退出——原 code 0 被 start.py watchdog 误判为崩溃
        else:
            print(f"监听失败: {e}")
            print(f"尝试回退 IPv4 127.0.0.1:{PORT}...")
            try:
                app.run(host='127.0.0.1', port=PORT, debug=False, threaded=True)
            except OSError as e2:
                print(f"\n[X] 端口 {PORT} 仍被占用，启动失败: {e2}")
                sys.exit(1)
    except Exception as e:
        print(f"监听失败，回退 IPv4 127.0.0.1:{PORT}: {e}")
        try:
            app.run(host='127.0.0.1', port=PORT, debug=False, threaded=True)
        except OSError as e2:
            print(f"\n[X] 端口 {PORT} 仍被占用，启动失败: {e2}")
            sys.exit(1)
