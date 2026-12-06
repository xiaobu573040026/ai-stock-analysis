# -*- coding: utf-8 -*-
"""Windows 可执行文件解析 —— 单一真相源（T118 / DM-252 衍生）。

背景（DM-252 · T117 实测）：由 Git-Bash / MSYS 风格 shell 启动的进程继承的 PATH
是 Unix 风格（`/c/Windows/System32/...`），而 Windows `CreateProcess` **无法**据此
搜到 `System32\\WindowsPowerShell\\v1.0\\powershell.exe`（该目录仅经 PATH 可达、
不在默认 System32 直查范围内）→ 裸名 `powershell` 抛 FileNotFoundError
（`[WinError 2] 系统找不到指定的文件`）→ 调用方**静默失效**（进程枚举恒空表 /
监工静默 / 管理页永远"未知"）。

T117 已在 4 处各自补了「先试裸名 → 回退已知绝对路径」的解析：
    · `dev.py::_resolve_powershell`
    · `tools/research/leak_check.py::_ps_exe`
    · `tools/autoloop/viewer_server.py::_find_powershell`
    · `backend/routes/mcp_admin.py`（`_is_running` 内联）
**逻辑重复 = 易各自漂移**（改一处忘另一处 ⇒ 又回到 DM-252 的静默失效）。
T118 把该逻辑收敛到本模块一处：`resolve(name, extra_abs_paths=None)`。

导入方式（`tools/` 与 `backend/` 无共同包根，不能直接 `import`）：调用方用一个
**逐字一致**的引导函数 `_win_exe()` 按文件路径加载本模块（护栏
`tools/research/test_exe_resolver.py` 断言 4 处引导函数归一化文本相同，防漂移）。

只依赖标准库（os / shutil），零第三方依赖。
"""
import os
import shutil

# 已知的绝对回退路径（按优先级）。**新增 / 修改只改这里** —— 调用方不再各持一份。
# 仅在 `shutil.which(name)` 失败后才用到（正常 Windows PATH 下零变化、行为同 T117 前）。
KNOWN_ABS = {
    'powershell': [
        r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe',
        r'C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe',   # 32 位回退
    ],
}


def resolve(name, extra_abs_paths=None):
    """定位可执行文件，返回其路径字符串。

    解析顺序：
        ① `shutil.which(name)` —— 正常 PATH 零变化（行为与 T117 修复前一致）
        ② `extra_abs_paths` 中**存在**的绝对路径（调用方补充）
        ③ `KNOWN_ABS[name]` 中**存在**的绝对路径
        ④ 兜底：原样返回 `name`（交给 subprocess 抛 FileNotFoundError —— 与修复前
           一致、仍可观测；**不静默、不返回 None**）

    返回 str（永不 None）：调用方无需再判空。
    """
    w = shutil.which(name)
    if w:
        return w
    for c in list(extra_abs_paths or []) + list(KNOWN_ABS.get(name, [])):
        if c and os.path.isabs(c) and os.path.exists(c):
            return c
    return name
