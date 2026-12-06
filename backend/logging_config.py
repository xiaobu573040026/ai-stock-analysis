# -*- coding: utf-8 -*-
"""统一日志配置（2026-11-21 标准化重写）。

标准行格式（固定 4 段，`|` 分隔，可直接 grep / awk / 正则解析）
────────────────────────────────────────────────────────────
    2026-11-21T03:40:12.345+08:00 | INFO  | stock-app.request  | GET /api/health [200] 3ms
    └─ ISO8601 本地时区·毫秒    └─ 5 宽  └─ 20 宽左对齐     └─ 自由文本

旧格式的三个问题（本次一并修掉）
  · 时间只有秒、无时区        → 无法和启动器/前端日志对时，跨文件排查要靠猜
  · `%(levelname)-7s` 宽 7    → 实际最长 WARNING(7)/CRITICAL(8) 对不齐，列错位
  · name 宽 15 会截断          → 'stock-app.request'(17) 直接被挤，看不出是哪个组件

级别策略
  · 文件 handler：INFO+（排查要靠它，不缩水），10MB × 5 滚动，UTF-8
  · 控制台 handler：默认 WARNING+（DM-161：每条业务日志双写会让 20 并发从 12ms 飙到 2126ms）
  · 环境变量 WB_LOG_CONSOLE=info 恢复控制台全量输出
  · 环境变量 WB_LOG_FORMAT=json 输出 JSON Lines（与 tools/launch.py --log-json 同构）

说明：后端 stdout/stderr 由 tools/launch.py 落到 logs/backend-YYYYMMDD.log；
本模块只管 logging 体系的 logs/app.log。两路日志的时间戳格式完全一致，可直接合并排序。
"""
import json as _json
import logging
import os
from datetime import datetime
from logging.handlers import RotatingFileHandler

LEVEL_WIDTH = 5
NAME_WIDTH = 20


class ISO8601Formatter(logging.Formatter):
    """`YYYY-MM-DDTHH:MM:SS.mmm+HH:MM` —— 本地时区、带毫秒，跨进程可对时。"""

    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created).astimezone()
        off = dt.strftime('%z')
        return (dt.strftime('%Y-%m-%dT%H:%M:%S.') + '%03d' % (dt.microsecond // 1000)
                + off[:3] + ':' + off[3:])


class JsonFormatter(logging.Formatter):
    """JSON Lines：{"ts","level","comp","msg", ...extras}"""

    def format(self, record):
        dt = datetime.fromtimestamp(record.created).astimezone()
        off = dt.strftime('%z')
        ts = dt.strftime('%Y-%m-%dT%H:%M:%S.') + '%03d' % (dt.microsecond // 1000) + off[:3] + ':' + off[3:]
        rec = {'ts': ts, 'level': record.levelname, 'comp': record.name,
               'msg': record.getMessage()}
        if record.exc_info:
            rec['exc'] = self.formatException(record.exc_info)
        return _json.dumps(rec, ensure_ascii=False)


def _build_formatter(json_mode=False):
    if json_mode:
        return JsonFormatter()
    # level 用左对齐 5 宽：DEBUG/INFO /WARN /ERROR/CRITICAL 一律等宽，列不会错位
    return ISO8601Formatter(
        '%(asctime)s | %(levelname)-5s | %(name)-20s | %(message)s'
    )


def setup_logging(log_dir='logs', log_level=logging.INFO):
    """安装文件 + 控制台双 handler（幂等：重复调用不会叠加 handler）。"""
    os.makedirs(log_dir, exist_ok=True)

    json_mode = os.environ.get('WB_LOG_FORMAT', '').lower() == 'json'
    fmt = _build_formatter(json_mode)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    _console_level = os.environ.get('WB_LOG_CONSOLE', 'warning').lower()
    console.setLevel(logging.INFO if _console_level in ('info', 'debug') else logging.WARNING)

    file_handler = RotatingFileHandler(
        os.path.join(log_dir, 'app.log'),
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding='utf-8',
    )
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.INFO)

    root = logging.getLogger()
    root.setLevel(log_level)
    # 幂等：清掉本模块此前挂上的同名 handler（热重载 / 重复 import 场景）
    for h in list(root.handlers):
        if getattr(h, '_stock_log_handler', False):
            root.removeHandler(h)
    for h in (console, file_handler):
        h._stock_log_handler = True
        root.addHandler(h)

    # 第三方噪声降级
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('werkzeug').setLevel(logging.WARNING)
    return root
