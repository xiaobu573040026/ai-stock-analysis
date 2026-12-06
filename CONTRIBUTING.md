# 贡献指南

感谢你愿意改这个项目。这里写的不是客套话，是**这个仓库真实踩过的坑**——按它做能省掉重复排查。

## 一、先把环境跑起来

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cd frontend && npm install && npm run build && cd ..
python -m backend               # http://127.0.0.1:8080
```

首次启动会生成 `data/.auth_token`。所有 `/api/*`（除 health/docs）都要带
`Authorization: Bearer <token>`，token 从 `GET /api/health` 拿。

## 二、改完必须跑这几条

```bash
python -m compileall -q backend          # 语法
python mcp/test_tools.py                 # 57 个用例，端到端
python -m pytest tests -q                # 契约与编码用例（需 pytest）
cd frontend && npm run build             # 前端必须能构建
```

改了路由/参数校验，再加一条畸形输入测试：

```bash
# 期望：400 + 中文原因，绝不 500
curl -s -X POST http://127.0.0.1:8080/api/strategy/signals \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"kline": null}'
```

**不接受「我看了一下没问题」**——贴命令和输出。

## 三、代码规范

- **命名见名知意**：不用 `a`/`tmp1`/`data2`。
- **单一职责**：一个函数一件事；不顺手改无关代码。
- **外部调用必有超时**：HTTP 要 `timeout`，前端要 `AbortController`。
- **异常要能降级，但不要伪装成功**：
  - 读缓存失败 → 可以当作「无缓存」继续
  - 读数据库失败 → **必须 500 + 原因**，绝不能返回 `200 + []`
    （否则前端下一次保存会把服务端历史全量覆盖）
- **长表达式拆开写**，写完立刻 `python -m compileall`。
  一行 300 字符的嵌套 `if` 里少个括号，报错会指向别处。

## 四、量化相关的硬规则

这部分不是风格问题，是**结论正确性**问题：

1. **任何准确率/收益率必须配基准。** 「81.88% 的胜率」没有基准就没有信息量。
2. **判定口径要说清松紧。** 同一策略宽松口径 +4.77%、严格口径可能为负；只报一个口径等于选择性呈现。
3. **基准必须与信号触发解耦。** 策略选不中它也要计入基准。策略和基准数字完全一致时，先怀疑基准写错了。
4. **PIT（point-in-time）校验。** 指标只能用第 `i` 根及之前的数据：
   同一根 bar 在 `limit=120` 与 `limit=140` 两个窗口下必须逐值相同。
5. **显著性先做子期稳定性。** 全样本 p<0.05 但 4 个子期里 2 个符号为负 → 不是有效信号。
6. **非独立样本不得报常规 z 值。** 同一只股票相邻 bar 高度相关，标准误会严重低估。
7. **多重比较要显式报告**：测了 8 个口径只报 1 个显著的，属于选择性报告。
8. **安慰剂检验**：`backend/backtesting/signal_significance.py` 的 `placebo_test()`，
   随机重排标签重算超额分布，真实值落在分布内 → 无信息量。

## 五、加一个策略

1. 在 `backend/strategies/` 新建文件，实现：

   ```python
   class MyStrategy(Strategy):
       name = 'my_strategy'
       display_name = '我的策略'
       def evaluate(self, indicators, scan_start):
           # indicators 已算好所有指标；scan_start 之前是预热区
           # 只能访问 indexes <= i 的数据
           ...
   ```

2. 在 `backend/strategies/registry.py` 注册。
3. 补一条测试：断言「第 i 个信号只用了 `kline[:i+1]`」。
4. 跑 `python mcp/test_tools.py`，界面与 MCP 会自动出现这个策略（都走注册库）。

## 六、加一个数据源

在 `backend/services/stock_service.py` 加 fetcher，注册到源优先级列表，
并给它**独立的熔断器**。注意：

- 「该标的在这个源没有数据」**不能**计入熔断（否则扫新股会把主源整轮打死）
- 熔断只由真实错误（超时、5xx、解析失败）触发

## 七、提交 PR

- 一个 PR 一件事；顺手修的无关问题请分开。
- 说明里写：**根因 / 改法 / 验证命令与输出 / 影响范围**。
- 涉及数据库结构变更，必须带迁移脚本（`backend/database/migrate.py`）。
- 涉及前端新图标：先跑 `node tools/check_icons.cjs fa-你的图标`，
  本项目字体是裁剪版，缺失字形会渲染成空白方块。

## 八、不要做的事

- ❌ 不要在代码里硬编码 API Key、token、本机绝对路径
- ❌ 不要提交 `data/`、`logs/`、`*.db`、`.env`、`ai_config.json`
- ❌ 不要为了让测试通过而放宽断言（应修实现，不是修期望）
- ❌ 不要引入需要联网才能跑的单测
- ❌ 不要把回测改成「当日收盘成交」——那会引入未来函数

## 九、报告问题

开 issue 时请带：操作系统、Python/Node 版本、复现命令、实际输出、期望行为。
如果是数据问题，附上标的代码与日期，方便对时。
