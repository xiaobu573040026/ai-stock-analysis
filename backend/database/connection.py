"""SQLite 数据库连接管理。

- WAL 模式支持并发读取
- 线程安全（每线程一个连接，通过 threading.local）
- 自动创建数据库文件和所有表
"""

import os
import sqlite3
import threading
from contextlib import contextmanager

# 数据库文件路径: <project_root>/data/stock_analysis.db
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DB_DIR = os.path.join(_BASE_DIR, 'data')
# T207：允许 env `STOCK_DB_PATH` 覆盖落点——供测试脚本 `subprocess` spawn 出的
# `python -m backend` 子进程把库指向**进程唯一临时库**（见
# tools/research/persist_isolation.isolated_env）。未设该 env 时行为**逐字不变**
# （默认仍 <project_root>/data/stock_analysis.db，生产启动器 dev.py 不带此 env）。
# 背景：父进程的 `isolate_db()` 只改本进程的 `connection.DB_PATH`，管不到 spawn 子进程
# （子进程重新 import 本模块）⇒ 子进程落生产库（T207 实测 `m56` 写 ai_usage）。
_ENV_DB_PATH = (os.environ.get('STOCK_DB_PATH') or '').strip()
if _ENV_DB_PATH:
    DB_PATH = os.path.abspath(_ENV_DB_PATH)
    _DB_DIR = os.path.dirname(DB_PATH)
else:
    DB_PATH = os.path.join(_DB_DIR, 'stock_analysis.db')

# DDL 文件路径
_SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'schema.sql')

# 线程本地存储：每个线程维护自己的连接
_local = threading.local()


def _get_connection() -> sqlite3.Connection:
    """获取当前线程的数据库连接（不存在则创建）。"""
    conn = getattr(_local, 'connection', None)
    if conn is None:
        os.makedirs(_DB_DIR, exist_ok=True)
        conn = sqlite3.connect(
            DB_PATH,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
            timeout=15,  # DM-115: 写并发 busy timeout（多线程同时写不报 database is locked）
        )
        # WAL 模式：允许并发读取，写入性能更好
        conn.execute('PRAGMA journal_mode=WAL')
        # DM-115: 写锁等待 15s（配合 timeout，WAL 下多写者排队不抛错）
        conn.execute('PRAGMA busy_timeout=15000')
        # DM-115: WAL + NORMAL：崩溃最多丢最后几毫秒事务，性能更高（不用 FULL 每次 fsync）
        conn.execute('PRAGMA synchronous=NORMAL')
        # 启用外键约束
        conn.execute('PRAGMA foreign_keys=ON')
        # 返回 Row 对象，可通过列名访问
        conn.row_factory = sqlite3.Row
        _local.connection = conn
    return conn


@contextmanager
def get_db():
    """上下文管理器，返回一个数据库连接。

    用法::

        with get_db() as conn:
            conn.execute('SELECT 1')
    """
    conn = _get_connection()
    try:
        yield conn
    except BaseException:
        # DM-121：异常回滚——原 finally 只 pass，语句异常后事务悬空（in_transaction=True），
        # 同线程下个 commit 把半成品落库（全量替换半清空）、其他线程写被锁等 15s
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    else:
        # 2026-10-09（并发写竞态修复，实测复现）：
        # 正常退出（无异常）时，若事务仍未提交，必须回滚释放锁 —— 原实现什么都不做。
        #
        # 故障链：
        #   ① `INSERT OR IGNORE` 即使被 IGNORE，也已经发出了 BEGIN（写事务已开始）
        #   ② 调用方检查 `changes()==0` 后 `return 409`（提前返回，未 commit）
        #   ③ 原实现在此不 rollback → 写锁悬空持有；而连接是 **threading.local 长期存活**的，
        #      不会被 GC 关闭 → 锁一直不放
        #   ④ 其他线程的写请求排队，`busy_timeout=15000` 超时 → sqlite3.OperationalError:
        #      database is locked → HTTP 500
        #
        # 实测：8 请求打同一只股票 + 5 请求打不同股票混合并发 → {500:6, 409:2, 200:5}，
        # 6 个 500 耗时均 16.4~16.5s（正是 busy_timeout 超时）。
        # 对照组（仅并发 10 只不同股票、无 409 分支）→ 10/10 成功、0.8s，无 500。
        # 修复：读事务/未提交写事务一律在退出时回滚（调用方需要落库的会显式 commit）。
        try:
            if conn.in_transaction:
                conn.rollback()
        except Exception:
            pass
    # 正常退出不自动 commit（调用方显式 commit，保持既有契约）


def _ensure_schema_columns(conn):
    """幂等「加列」迁移（T171 / T185）。

    `CREATE TABLE IF NOT EXISTS` 只建**新库**——已存在的表**不会**补上 schema.sql 里新增的列。
    本函数把「后来新增的列」按 `PRAGMA table_info` 探测后 `ALTER TABLE ... ADD COLUMN` 补齐，
    对已存在旧库与新库都幂等（新库已含该列 ⇒ 跳过）。

    当前需要补的列：
      · `ai_messages.notice`（T171）—— AI 可见性提示胶囊文案随会话持久化（原无此列 ⇒ 刷新后丢失）。
      · `ai_messages.{agent, show_card, collapsed, show_thinking, strategy_name, strategy,
        thinking_content}`（T185）—— 前端 `persistSession` 白名单字段与后端列集**逐一对齐**
        （原只对齐了 notice ⇒ 其余字段往返后恒为默认值）。

    注：此处刻意**每条列一句显式 `ALTER`**（而非循环拼列名）—— 判据正则要求
    `ALTER TABLE ai_messages ADD COLUMN <col>` 逐列可 grep（T171/T185 护栏 T1/T3 依赖此形态）。
    """
    have = {r['name'] for r in conn.execute('PRAGMA table_info(ai_messages)').fetchall()}
    if 'notice' not in have:
        conn.execute("ALTER TABLE ai_messages ADD COLUMN notice TEXT DEFAULT ''")
    if 'agent' not in have:
        conn.execute('ALTER TABLE ai_messages ADD COLUMN agent INTEGER DEFAULT 0')
    if 'show_card' not in have:
        conn.execute('ALTER TABLE ai_messages ADD COLUMN show_card INTEGER DEFAULT 0')
    if 'collapsed' not in have:
        conn.execute('ALTER TABLE ai_messages ADD COLUMN collapsed INTEGER DEFAULT 0')
    if 'show_thinking' not in have:
        conn.execute('ALTER TABLE ai_messages ADD COLUMN show_thinking INTEGER DEFAULT 0')
    if 'strategy_name' not in have:
        conn.execute("ALTER TABLE ai_messages ADD COLUMN strategy_name TEXT DEFAULT ''")
    if 'strategy' not in have:
        conn.execute("ALTER TABLE ai_messages ADD COLUMN strategy TEXT DEFAULT ''")
    if 'thinking_content' not in have:
        conn.execute("ALTER TABLE ai_messages ADD COLUMN thinking_content TEXT DEFAULT ''")


def init_db():
    """初始化数据库：创建所有表和索引（如果不存在）。

    读取 schema.sql 执行 DDL，幂等操作。
    """
    with open(_SCHEMA_PATH, 'r', encoding='utf-8') as f:
        schema_sql = f.read()
    with get_db() as conn:
        conn.executescript(schema_sql)
        # T171：给已存在的旧库补齐 schema.sql 后新增的列（CREATE TABLE IF NOT EXISTS 不补列）
        _ensure_schema_columns(conn)
        conn.commit()
