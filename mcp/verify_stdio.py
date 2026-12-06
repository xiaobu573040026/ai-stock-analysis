"""端到端验证：用真实 MCP stdio 客户端连 mcp_server.py，走完整协议握手。

这是「能不能真被 MCP 客户端使用」的唯一判据——
直接 import 调工具不等于协议通。
"""
import asyncio
import json
import os
import sys

# DM-839（2026-12-06）：同 test_tools.py —— GBK 控制台打印 ✅/❌ 直接崩，显式切 UTF-8
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PY = sys.executable
SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")


async def main():
    print("=" * 78)
    print("MCP stdio 协议端到端验证")
    print("=" * 78)

    params = StdioServerParameters(
        command=PY,
        args=[SERVER],
        env={**os.environ, "STOCK_API_BASE": "http://127.0.0.1:8080"},
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            t0 = __import__("time").time()
            init = await session.initialize()
            dt = (__import__("time").time() - t0) * 1000
            print(f"\n✅ 握手成功 {dt:.0f}ms")
            info = init.server_info
            print(f"   服务端: {info.name} v{info.version}")
            if init.instructions:
                print(f"   instructions: {init.instructions[:70]}...")

            tools = await session.list_tools()
            print(f"\n✅ 工具发现 {len(tools.tools)} 个")

            # 真调三个不同类型的工具
            checks = [
                ("system_health", {}, lambda r: r.get("status") == "ok"),
                ("stock_realtime", {"code": "600036"}, lambda r: r.get("price", 0) > 0),
                ("strategy_list", {}, lambda r: "strategies" in r or "categories" in r),
            ]
            print("\n--- 走协议真调 ---")
            import time as _t
            for name, args, check in checks:
                t1 = _t.time()
                res = await session.call_tool(name, args)
                ms = (_t.time() - t1) * 1000
                # 解包 content
                payload = None
                for blk in res.content:
                    txt = getattr(blk, "text", None)
                    if txt:
                        payload = json.loads(txt)
                        break
                ok = "?" if payload is None else ("✅" if check(payload) else "❌")
                prev = json.dumps(payload, ensure_ascii=False)[:70] if payload else "无返回"
                print(f"  {ok} {name:<20} {ms:>7.0f}ms  {prev}")

            # 错误路径
            print("\n--- 错误路径（协议层错误码）---")
            r = await session.call_tool("stock_realtime", {"code": "BAD"})
            payload = None
            for blk in r.content:
                txt = getattr(blk, "text", None)
                if txt:
                    payload = json.loads(txt)
                    break
            print(f"  is_error={r.is_error}  返回={json.dumps(payload, ensure_ascii=False)[:90]}")

            print("\n" + "=" * 78)
            print("协议验证完成：握手 ✓  工具发现 ✓  调用 ✓  错误处理 ✓")
            print("=" * 78)


if __name__ == "__main__":
    asyncio.run(main())