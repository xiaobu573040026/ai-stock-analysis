# 第三方组件与引用声明

本项目站在不少开源项目与公开数据接口之上。这里逐项列出**用在哪、什么许可证、是否需要保留声明**。
如果你发现遗漏或署名不当，请开 issue，会立即修正。

---

## 一、直接内嵌的第三方代码

### chan.py — 缠论计算引擎

| 项 | 内容 |
|---|---|
| 上游 | <https://github.com/Vespa314/chan.py> |
| 作者 | Memos |
| 许可证 | MIT（© 2022 Memos） |
| 位置 | `third_party/chanpy/` |
| 用途 | 笔（Bi）、线段（Seg）、中枢（ZS）、买卖点（BuySellPoint）的识别，供「缠论买点」类策略与选股使用 |
| 改动 | **核心算法未改动**。仅作为库被 `backend/strategies/chan_bsp.py` 等模块 import 调用；仓库内保留原始 `LICENSE` 与 `README.md`。已剔除上游的 `.git` 元数据与文档截图（`Image/`）以控制仓库体积，代码文件保持原样。 |

> 特别致谢：缠论的形式化本身争议很大，chan.py 把「笔/线段/中枢」落成了可运行的代码，
> 是本项目「缠论买点」功能的全部基础。没有它，这部分只能停留在概念上。

---

## 二、运行时依赖（后端，Python）

| 包 | 版本要求 | 许可证 | 用途 |
|---|---|---|---|
| Flask | >=2.3.0 | BSD-3-Clause | Web 框架 |
| flask-cors | >=4.0.0 | MIT | 跨域 |
| requests | any | Apache-2.0 | HTTP 客户端 |
| httpx | any | BSD-3-Clause | 异步/流式 HTTP（AI 流式输出） |
| pandas | any | BSD-3-Clause | 数据处理 |
| numpy | any | BSD-3-Clause | 数值计算 |
| akshare | any | MIT | 备用数据源（财务/行业/板块） |
| markdown | any | BSD-3-Clause | 报告渲染 |
| TA-Lib | 可选 | BSD-3-Clause | 技术指标加速；**未安装时项目仍可运行**，K 线页指标改由内置实现计算 |

## 三、运行时依赖（前端，npm）

| 包 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| vue | 3.5.x | MIT | 框架 |
| vue-router | 4.x | MIT | 路由 |
| pinia | 2.x | MIT | 状态管理 |
| lightweight-charts | 5.x | **Apache-2.0**（© TradingView） | K 线渲染 |
| marked | 18.x | MIT | Markdown 渲染 |
| markdown-it + anchor / task-lists / texmath | 15.x / 9.x / 2.x / 1.x | MIT / MIT / ISC / MIT | 文档渲染 |
| katex | 0.18.x | MIT | 数学公式 |
| shiki | 3.x | MIT | 代码高亮 |
| vite | 5.x | MIT | 构建 |
| @vitejs/plugin-vue | 5.x | MIT | Vue 插件 |

> `lightweight-charts` 为 Apache-2.0：使用时需保留其 NOTICE 与许可证声明，本项目未修改其源码，
> 仅通过 npm 依赖引入，构建产物中保留其版权声明。

## 四、图标

**Font Awesome Free** — <https://fontawesome.com/>
- 图标：CC BY 4.0
- 字体：SIL OFL 1.1
- 代码：MIT

本项目使用其 **SVG/CSS 裁剪子集**（`frontend/src/assets/fontawesome/`）。因字体文件做了裁剪，
部分图标字形缺失，故仓库内提供 `tools/check_icons.cjs` 用于发布前检测。

## 五、数据来源

本项目的行情与基础资料来自以下**公开接口**，仅做个人研究用途的聚合展示，不存储、不转售原始行情数据：

- 新浪财经（日/周/分钟 K 线、实时报价）
- 腾讯财经（备用行情）
- 东方财富（数据中心：资金流、板块、行业）
- akshare 上游各公开源

各数据源的使用条款归其运营方所有。**请勿将本项目用于批量抓取、商业分发或规避对方访问限制。**

## 六、方法论与思想的引用

| 来源 | 用在哪 |
|---|---|
| Eugene Fama & Kenneth French 的三因子/五因子框架 | 选股因子的构造思路（市值、估值、动量） |
| Bailey & López de Prado, *The Deflated Sharpe Ratio* / *PBO* | `backend/backtesting/pbo.py`、`cpcv.py` 的过拟合检验实现 |
| 缠中说禅《教你炒股票》系列 | 缠论概念定义（笔/线段/中枢/三类买卖点），代码实现见 chan.py |
| 海龟交易法则（Turtle Trading） | 部分突破类策略的仓位与止损框架 |

以上仅为**思想与公式**的借鉴，代码为独立实现，未复制其出版物原文。

---

## 七、许可证兼容性说明

- 本项目主体为 **MIT**。
- 内嵌的 chan.py 亦为 **MIT**，兼容。
- `lightweight-charts`（Apache-2.0）以**依赖**方式引入而非内嵌源码，MIT 项目可安全使用；
  分发构建产物时需保留其版权与 NOTICE 声明。
- 若你要把本项目用于商业闭源产品，请自行复核上述全部许可证（特别是 Apache-2.0 的专利条款与
  Font Awesome 的 CC BY 署名要求），本项目不提供法律意见。
