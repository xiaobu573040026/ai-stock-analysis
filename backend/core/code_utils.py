# -*- coding: utf-8 -*-
"""
core/code_utils.py — 股票代码规范化工具（纯逻辑层，无 Flask/IO 依赖，可独立单测）

模块化迁移第一刀（2026-08-17 P2，REFACTOR_RD.md 示范）：
- 从 stock_service / bs_cache 抽出的纯函数，四函数原样搬移，行为零变化
- 依赖关系：core ← services（stock_service/bs_cache 薄引用）
- 调用链：routes → services → core.code_utils
"""
import re

def _valid_code(code):
    """DM-101 / DM-161：股票代码格式校验——6 位数字 或 sh/sz/bj+6 位。
    路由层统一防御（防路径穿越/SSRF/脏数据进缓存路径与 URL 拼接）

    ⚠️⚠️ DM-161 修复（P0）：原来用 `\\d{6}` —— **Python 的 `\\d` 匹配所有
    Unicode 数字**，不只是 ASCII。实测通过校验的非法输入：
        '６０００３６'（全角）      '١٢٣٤٥٦'（阿拉伯-印度）   '६०००३६'（天城文）
    危害链条（实测复现）：
        非法代码过校验 → 进数据源 → 查不到 → 上报"无数据"×3
        → **数据源熔断 600 秒** → 全部请求走慢源
        → /api/evolve/synthesize 从 13s 变成 **152s**
    即：**一个全角数字请求就能拖慢整个系统 10 分钟**。
    修法：`\\d` → `[0-9]`（只认 ASCII 数字）。
    """
    c = str(code or '').strip().lower()
    return bool(re.fullmatch(r'(sh|sz|bj)?[0-9]{6}', c))

def _pure_code(code):
    """去掉 sh/sz/bj 前缀，返回 6 位纯代码"""
    code = str(code).strip()
    for pre in ('sh', 'sz', 'bj'):
        if code.startswith(pre):
            return code[2:]
    return code


def _ascii_digits(s) -> str:
    """只保留 ASCII 数字字符 '0'-'9'，丢弃其余一切。

    ⚠️ DM-161：**不要用 `ch.isdigit()` 或 `str.isdigit()` 过滤用户输入的数字**。
    实测（Python 语义）：
        '６０００３６'.isdigit() → True   （全角）
        '١٢٣٤٥٦'.isdigit()     → True   （阿拉伯-印度）
        '²'.isdigit()          → True   （上标，但 int('²') 抛 ValueError）
    即 `.isdigit()` / 正则 `\\d` 都按 **Unicode 数字**判定，会让非 ASCII 输入
    穿透校验，进到下游数据源/缓存/文件路径。

    本函数用范围比较 `'0' <= ch <= '9'`，语义无歧义 ——
    凡是"从用户输入里提取股票代码"的场景一律用它。

    （同类坑在 stock_kline.py 的 limit 参数上已踩过一次，见那里的注释；
      本次把它推广到所有 code 提取点。）
    """
    return ''.join(ch for ch in str(s or '') if '0' <= ch <= '9')

def _prefix_code(code):
    """给股票代码加市场前缀

    DM-122：920 是北交所新代码段（4x/8x 为传统段），漏判会返回无前缀裸码，
    下游按沪/深处理导致数据源取不到。
    """
    code = str(code).strip()
    if code.startswith(('sh', 'sz', 'bj')):
        return code
    if code.startswith('6'):
        return f'sh{code}'
    if code.startswith(('0', '3')):
        return f'sz{code}'
    if code.startswith(('4', '8', '920')):
        return f'bj{code}'
    return code

