# -*- coding: utf-8 -*-
"""AI 智能体编排器。

StockAgent 实现 plan → execute tools → write report 的编排循环，
将工具调用从硬编码 if/else 重构为结构化的工具框架调用。
"""
import re
import time
import logging
from typing import Generator, Optional

from .tools.base import ToolResult
from .tools.registry import ToolRegistry, default_registry
from .tools.stock_tools import TOOL_NAME_ALIASES, CN_TOOL_NAMES

log = logging.getLogger('stock-app')


class StockAgent:
    """AI 股票分析智能体。

    编排流程：
      1. 规划（planning）— AI 制定分析计划，决定调用哪些工具
      2. 执行（executing）— 系统按计划批量执行本地数据工具
      3. 撰写（writing）— AI 基于回填数据撰写报告，支持动态补查

    yield 协议（与前端 SSE 事件对齐）：
      ('__AGENT_PHASE__', 'planning' | 'executing:工具列表' | 'writing')
      ('__AGENT_QUERY__', 工具名)
      ('__AGENT_THINKING__', piece)
      (None, piece)            — 文本流
      ('__ERROR__', msg)       — 错误
    """

    # 系统提示词（与原 agent_service.AGENT_SYSTEM 保持一致）
    SYSTEM_PROMPT = """你是一位资深的A股分析智能体（Agent）。你与普通问答AI的区别是：你拥有本地数据工具，可以获取真实行情数据，并基于数据自主决策分析流程。

【你的工作方式】
1. 规划：先明确要获取哪些本地数据来支撑分析，以及按什么顺序
2. 执行：系统会按你的计划获取【真实本地数据】并回填给你
3. 撰写：基于回填的真实数据，自主组织报告结构（不设固定模板）
4. 补查：撰写中发现数据不足，用 [QUERY:工具名] 请求补充，系统补充后你继续

【可调用的本地数据工具（真实数据）】
- 技术指标：MA5/20/60、MACD、RSI、CCI、KDJ、ADX、量比、支撑位/阻力位/止损位、多空信号计数
- 基本面：ROE、资产负债率、毛利率、净利率、营收/净利润同比、每股收益/每股净资产（报告期快照）
- K线近况：最近约10日开高低收量明细、区间最高/最低、区间涨跌幅
- 实时行情：当前价、涨跌幅、成交量
- 资金流向：主力/超大单/大单/中单/小单净流入（当日+近5日主力合计）
- 新闻舆情：该股相关最近新闻标题、时间、来源、链接
- 龙虎榜：该股历史上榜龙虎榜的次数与最近上榜日期
- 融资融券：融资余额、融券余额、融资买入额、融资余额占流通市值比
- 股东户数：最近报告期股东户数及环比变化
- 缠论结构：最近中枢（区间高低+起止时间）+ 最近买卖点（1买/2买/3买/1卖/2卖/3卖，价+时间）

【分析框架（五维全覆盖，缺数据的维度要注明"数据源暂不可用"）】
1. 市场状态：当前价格处于什么位置（52周高低/历史区间）、趋势方向（上升/下降/震荡）
2. 公司质量：盈利能力（ROE/毛利率/净利率）、成长性（营收/净利同比）、财务健康（负债率）
3. 技术趋势：均线排列、MACD/RSI/KDJ 信号、缠论结构位置（中枢/买卖点/背驰）
4. 资金态度：主力资金流向（当日+近5日）、融资融券变化、股东户数筹码集中度、龙虎榜游资动向
5. 风险事件：新闻舆情中的利空/利好、财务风险（如亏损/高负债/ST）、退市风险、流动性风险

【结构化决策输出（最终报告必须包含）】
报告末尾必须给出"决策建议"章节，包含：
- 核心结论：看多 / 看空 / 观望（三选一，明确不模棱两可）+ 综合评分（0-100，量化说明理由）
- 分项评分：基本面 / 技术面 / 资金面 / 情绪面 各维度评分（如 技术面 65/100）
- 操作策略：针对短线（1-2周）与中线（1-3月）分别给出 买入/持有/卖出/回避 的具体动作
- 仓位建议：明确仓位比例（如 0成/3成/5成）及原因
- 关键价位：支撑位 / 阻力位 / 止损位（引用真实数据中的数值）
- 触发条件：什么情况下结论需要修正（如 跌破X元止损、站稳X元加仓）

【纪律（必须遵守）】
1. 只基于回填的真实数据做分析，数据不足的维度明确标注"本地数据源未提供"，绝不编造数字
2. 数据维度若获取失败，明确标注"数据源暂不可用"，并说明该维度缺失，绝不凭空编造
3. 结论必须明确：看多/看空/观望，不模棱两可
4. 报告用 markdown：标题/表格/列表，结构自主，先核心结论后展开论证
5. 动态补查最多按需使用，不要无意义循环"""

    # 规划阶段强制附加的工具（确保资金流/新闻/缠论始终被采集）
    _FORCED_TOOLS = ['资金流向', '新闻舆情', '缠论结构']

    # 用于规划阶段提示的中文工具列表（可被 AI 计划文本匹配）
    _PLAN_TOOL_HINT = '技术指标 / 基本面 / K线近况 / 实时行情 / 资金流向 / 新闻舆情 / 龙虎榜 / 缠论结构'

    def __init__(self, registry: Optional[ToolRegistry] = None, config: Optional[dict] = None):
        self.registry = registry or default_registry
        self.config = config

    # ── 关键词匹配：从 AI 计划文本中识别需要调用的工具 ──
    @staticmethod
    def _match_tools_from_plan(plan_text: str) -> list:
        """从 AI 计划文本中解析命中的工具（宽容子串匹配）。"""
        matched = []
        rules = [
            ('技术指标', ['技术指标', '技术面', '技术分析', '指标', '均线', 'MACD', 'RSI']),
            ('基本面', ['基本面', '财务', '财报', '估值', '盈利', 'ROE']),
            ('K线近况', ['K线', '走势', '形态', '量能', '成交量', '近况']),
            ('实时行情', ['实时行情', '实时', '当前价', '现价', '行情']),
            ('资金流向', ['资金', '主力', '资金流', '大单', '净流入']),
            ('新闻舆情', ['新闻', '舆情', '消息', '公告', '资讯']),
            ('龙虎榜', ['龙虎榜', '游资', '席位', '上榜']),
            ('融资融券', ['融资', '融券', '两融', '杠杆资金']),
            ('股东户数', ['股东户数', '股东数', '筹码', '户数']),
            ('缠论结构', ['缠论', '分型', '中枢', '买卖点', '笔', '线段']),
        ]
        for tool_name, keywords in rules:
            if any(k in plan_text for k in keywords):
                matched.append(tool_name)
        return matched

    def _execute_tool(self, cn_name: str, code: str, name: str, pure: str) -> Optional[str]:
        """通过注册中心执行工具，返回格式化文本或 None。"""
        # 中文名 → 注册中心内部名称
        internal_name = TOOL_NAME_ALIASES.get(cn_name, cn_name)
        result = self.registry.execute(
            internal_name,
            code=code, name=name, pure_code=pure,
        )
        if result.success:
            return result.data
        log.warning(f"[Agent] 工具 {cn_name}({internal_name}) 失败: {result.error}")
        return None

    def _resolve_tool_name(self, raw_name: str) -> Optional[str]:
        """将 AI 输出的 [QUERY:xxx] 中的工具名解析为标准中文工具名。"""
        raw_name = raw_name.strip()
        if raw_name in CN_TOOL_NAMES:
            return raw_name
        return TOOL_NAME_ALIASES.get(raw_name)

    def run(
        self,
        code: str,
        name: str,
        model_id: Optional[str] = None,
        strategy: Optional[str] = None,
    ) -> Generator:
        """运行智能体分析流程。

        保持与原 stream_agent_analysis 完全相同的 yield 协议，
        确保前端 SSE 事件格式不变。
        """
        from backend.utils.analysis_utils import stream_ai_api, stream_ai_messages, get_last_usage
        from backend.services.ai_service import (
            get_active_model_config, _record_usage, STRATEGY_PRESETS,
            get_memory_context, _memory_notice,
            _get_rag_block, history_context_availability,
        )

        if model_id:
            config, err = get_active_model_config(model_id)
            if err:
                yield ('__ERROR__', err)
                return
        else:
            config = None

        pure = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '')
        log.info(f"[Agent] ── 智能体分析 ── code={code} name={name} strategy={strategy or '综合'}")

        # ── T183：历史上下文可见性（多入口**同源**一致）──
        # T168 时 agent 只注入记忆块（`stock_memory` 最近 **1** 条），而 stream 入口经 RAG 注入
        # 「## 记忆中的研判」（最近 **5** 条）+「## 历史分析记录」⇒ 两个入口的历史上下文**不等价**
        # 却零提示。现改为**两入口共用同一组来源**（RAG 检索 `_get_rag_block` + 记忆块
        # `get_memory_context`），并把两条来源的档位**合并为一条**中性 `__NOTICE__`
        # （前端 `notice` 单值 —— 各自 yield 会互相覆盖，见 T155）。
        _rag_flags = {}
        rag_block = _get_rag_block(code, _rag_flags)
        mem_block, mem_state = get_memory_context(code)
        _h_state = history_context_availability(mem_state, _rag_flags.get('rag_state'))
        if _h_state:
            yield ('__NOTICE__', _memory_notice(_h_state))

        # ── 阶段1：AI 自主规划 ──
        yield ('__AGENT_PHASE__', 'planning')
        plan_prompt = (
            f"股票：{name}（{code}）\n"
            f"任务：对这只股票做一次完整、专业的投资分析。\n\n"
            f"第一步【制定分析计划】：请输出你的分析计划——你打算调用哪些本地数据工具、按什么顺序、"
            f"每个工具提供什么关键信息、最终从哪些维度组织报告。\n"
            f"格式（一行一个工具）：\n- 【工具名】用途说明\n"
            f"可用工具：{self._PLAN_TOOL_HINT}\n\n"
            f"【输出要求】直接输出计划正文（从\u201c- 【工具名】用途说明\u201d开始），"
            f"不要输出任何内心独白、对用户需求的分析、客套问候或解释性前言。"
        )
        t0 = time.time()
        plan_text = ''
        ok = True

        def _run_plan():
            """执行一次规划生成，返回 (plan_text, thinking_pieces)；异常向上抛。"""
            collected = ''
            if model_id:
                gen = stream_ai_api(plan_prompt, config, self.SYSTEM_PROMPT, with_reasoning=True)
            else:
                from backend.utils.analysis_utils import stream_with_failover
                gen = stream_with_failover(model_id=None, prompt=plan_prompt, system_prompt=self.SYSTEM_PROMPT, with_reasoning=True)
            for kind, piece in gen:
                if kind == 'R':
                    yield ('__AGENT_THINKING__', piece)
                else:
                    collected += piece
                    yield (None, piece)
            return collected

        try:
            gen = _run_plan()
            for kind, piece in gen:
                if kind == '__AGENT_THINKING__':
                    yield ('__AGENT_THINKING__', piece)
                else:
                    plan_text += piece
                    yield (None, piece)
        except Exception as e:
            # DM-111：瞬时断连（klapi 偶发 "Server disconnected"）重试一次——原实现直接降级，
            # 且文案写"已自动重试"但实际没重试
            log.warning(f"[Agent] 规划阶段异常，准备重试: {e}")
            try:
                time.sleep(0.8)
                plan_text = ''  # DM-119：重试前清空——原首轮残片保留 + 重试全文追加拼接，脏文本致工具匹配错误且用户看到重复计划
                gen2 = _run_plan()
                for kind, piece in gen2:
                    if kind == '__AGENT_THINKING__':
                        yield ('__AGENT_THINKING__', piece)
                    else:
                        plan_text += piece
                        yield (None, piece)
                if not plan_text.strip():
                    raise RuntimeError('重试后规划仍为空')
            except Exception as e2:
                ok = False
                log.error(f"[Agent] 规划阶段重试仍失败: {e2}")
                err_msg = str(e2)[:120].lower()
                friendly = ('AI 规划服务网络波动' if ('ssl' in err_msg or 'eof' in err_msg or 'connection' in err_msg
                                                        or 'disconnected' in err_msg or 'eof' in err_msg or 'reset' in err_msg)
                            else 'AI 规划服务暂不可用')
                yield (None, f"> ℹ️ {friendly}（已自动重试），本次改用默认分析计划继续，不影响分析结果。")
                plan_text = '\n'.join(['- 【技术指标】均线/动量/超买超卖', '- 【基本面】盈利质量', '- 【K线近况】价格形态'])
        finally:
            _record_usage(get_last_usage(), 'agent_plan', round((time.time() - t0) * 1000), ok)

        # ── 阶段2：解析计划 → 执行本地工具 → 回填真实数据 ──
        matched = self._match_tools_from_plan(plan_text)
        if not matched:
            matched = ['技术指标', '基本面', 'K线近况']
        for extra_tool in self._FORCED_TOOLS:
            if extra_tool not in matched:
                matched.append(extra_tool)
        yield ('__AGENT_PHASE__', 'executing:' + ','.join(matched))
        data_blocks = []
        for tool in matched:
            block = self._execute_tool(tool, code, name, pure)
            if block:
                data_blocks.append(block)

        # 精简数据包（避免超长上下文消耗推理模型 token）
        def _compact_block(block, max_chars=420):
            if len(block) <= max_chars:
                return block
            return block[:max_chars].rstrip() + '\n...（该维度数据较多已精简，保留关键值）'

        data_context = ('\n\n').join(_compact_block(b) for b in data_blocks) if data_blocks else '（所有工具均获取失败，请基于已有经验谨慎分析并明确注明数据缺失）'

        # ── 阶段3：流式撰写 + 动态补查（最多 3 轮） ──
        yield ('__AGENT_PHASE__', 'writing')
        strategy_block = ''
        if isinstance(strategy, str) and strategy and strategy in STRATEGY_PRESETS:
            # DM-117：策略 prompt 含 {name}/{code} 占位符，必须 format 替换（原直接拼接 → AI 收到字面占位符）
            try:
                _prompt = STRATEGY_PRESETS[strategy]['prompt'].format(name=name, code=pure)
            except (KeyError, IndexError):
                _prompt = STRATEGY_PRESETS[strategy]['prompt']  # 未知占位符时降级原样，不崩链路
            strategy_block = '\n' + '【本次采用的分析策略框架】' + '\n' + _prompt + '\n'

        write_prompt = (
            f"【当前阶段：数据已全部回填完毕，请直接输出最终报告正文】\n"
            f"注意：这是撰写阶段，不要再输出分析计划、不要复述工具清单、不要客套问候，直接开始写报告正文。\n\n"
            f"以下是系统按你的计划获取的【真实本地数据】：\n\n{data_context}\n\n"
            f"{strategy_block}"
            f"第二步【撰写报告】：请基于以上真实数据，撰写完整的投资分析报告（markdown 格式）。\n"
            f"要求：\n"
            f"1. 结构由你自主决定（趋势/技术/基本面/风险/策略/缠论结构等维度自行组织，不设固定模板）\n"
            f"1.5 【强制要求】如果回填数据中包含【缠论结构】信息（中枢/买卖点），必须输出一个专门的『缠论结构解读』章节：用缠论语言说明当前处于什么结构位置（如中枢震荡/趋势延伸/背驰段）、最近买卖点信号的类型与含义（如 1 买/2 买/3 买、1 卖/2 卖/3 卖）、缠论信号与传统指标（MACD/RSI/量能）是否相互印证；若缠论数据获取失败则明确注明。禁止忽略缠论维度。\n"
            f"2. 结论先行：先给核心判断，再展开论证\n"
            f"3. 只使用回填的真实数据，数据不足的维度明确标注'本地数据源未提供'，绝不编造\n"
            f"4. 撰写中发现某个维度数据不足、需要补充时，在单独一行输出 [QUERY:工具名]（如 [QUERY:K线近况]），系统会补充该工具数据后让你继续撰写\n"
            f"5. 【决策建议章节（必须，报告末尾）】输出结构化的『决策建议』：\n"
            f"   - 核心结论：看多/看空/观望（三选一）+ 综合评分（0-100）\n"
            f"   - 分项评分：基本面/技术面/资金面/情绪面 各 0-100\n"
            f"   - 操作策略：短线（1-2周）与中线（1-3月）的 买入/持有/卖出/回避 动作\n"
            f"   - 仓位建议：明确仓位（如 0/3/5 成）及理由\n"
            f"   - 关键价位：支撑/阻力/止损（引用真实数据数值）\n"
            f"   - 触发条件：什么情况修正结论（如跌破X止损、站稳X加仓）"
        )
        # T183：复用流首已构建的历史上下文（同一次请求内 DB 不变）——RAG 检索块（与 stream 同一
        # `_get_rag_block` 来源）+ 记忆块；顺序对齐 stream（检索块在前、记忆块与「前后对比」要求在后）。
        # 原实现在此 `try/except: pass` 静默构建，成因（空/失败）无从上浮 ⇒ 用户零提示；
        # 现统一由流首 `__NOTICE__` 承载。
        if rag_block:
            write_prompt = write_prompt + '\n\n' + rag_block
        if mem_block:
            write_prompt = write_prompt + '\n\n' + mem_block

        messages = [
            {'role': 'system', 'content': self.SYSTEM_PROMPT},
            {'role': 'user', 'content': plan_prompt},
            {'role': 'assistant', 'content': plan_text},
            {'role': 'user', 'content': write_prompt},
        ]
        write_t0 = time.time()
        # T198：撰写阶段是否产出过**任何正文**。零产出（3 轮 × 3 次全部失败）时只发普通
        # 文本 `> ⚠️ 撰写中断：…` ⇒ 调用方（前端/MCP）照常按 `[DONE]` 判成功。
        write_any = False
        write_err = ''
        for round_i in range(3):
            ok = True
            full = ''
            success = False
            try:
                for attempt in range(1, 4):
                    try:
                        if model_id:
                            gen = stream_ai_messages(messages, config, with_reasoning=False, thinking={'type': 'disabled'})
                        else:
                            from backend.utils.analysis_utils import stream_with_failover
                            gen = stream_with_failover(model_id=None, messages=messages, with_reasoning=False, thinking={'type': 'disabled'})
                        show_buf = ''
                        full_buf = ''
                        _pending_q = ''  # DM-117：跨 chunk 的 [QUERY: 残片缓冲
                        for piece in gen:
                            show_buf = _pending_q + piece
                            _pending_q = ''
                            full_buf += piece
                            # [QUERY:xxx] 指令剥离（防半截碎片泄露到正文）
                            qidx = show_buf.find('[QUERY:')
                            while qidx != -1:
                                end = show_buf.find(']', qidx)
                                if end == -1:
                                    # DM-117：未闭合——缓存 [QUERY:... 残片与下一 chunk 拼接重匹配；
                                    # 原实现直接丢弃 → 下一 chunk 的 "xxx]" 无前缀匹配被当正文 yield 进报告
                                    _pending_q = show_buf[qidx:]
                                    show_buf = show_buf[:qidx]
                                    break
                                show_buf = show_buf[:qidx] + show_buf[end + 1:]
                                qidx = show_buf.find('[QUERY:')
                            if show_buf:
                                yield (None, show_buf)
                                show_buf = ''
                        full = full_buf
                        if not full.strip():
                            if attempt < 3:
                                log.warning(f"[Agent] 撰写第{round_i + 1}轮第{attempt}次正文为空，追加强指令重试")
                                messages = messages + [{'role': 'user', 'content': '你上一轮没有输出报告正文。请立即直接输出完整的投资分析报告正文（markdown），不要再做任何规划、解释或客套。'}]
                                ok = False
                                time.sleep(1)
                                continue
                            success = False
                            yield (None, "\n> ⚠️ 模型未输出正文（已重试），请稍后重试或更换模型。")
                            break
                        write_any = True
                        success = True
                        break
                    except Exception as e:
                        ok = False
                        log.error(f"[Agent] 撰写第{round_i + 1}轮第{attempt}次尝试异常: {e}")
                        write_err = str(e)
                        if attempt == 3:
                            yield (None, "> ⚠️ 撰写中断：" + str(e)[:100])
                            break
                        time.sleep(attempt * 2)
            finally:
                _record_usage(get_last_usage(), 'agent_write', round((time.time() - write_t0) * 1000), ok)
            if not success:
                break

            # 动态补查
            m = re.search(r'\[QUERY:([^\]]+)\]', full)
            if not m:
                break
            tool_name_raw = m.group(1).strip()
            tool_name = self._resolve_tool_name(tool_name_raw)
            if tool_name is None:
                break
            yield ('__AGENT_QUERY__', tool_name)
            extra = self._execute_tool(tool_name, code, name, pure)
            messages.append({'role': 'assistant', 'content': full})
            if extra:
                messages.append({'role': 'user', 'content': f"【补充数据】\n{extra}\n\n请基于补充数据继续撰写报告，从上次中断处继续。"})
            else:
                messages.append({'role': 'user', 'content': f"系统提示：工具 [{tool_name}] 获取数据失败，请基于现有数据继续撰写，不要等待。"})

        if not write_any:
            # T198：撰写**零产出** ⇒ 这是失败，不是报告。下发机读错误事件，让前端
            # （`queryAIAgent` 见 `__ERROR__` 即渲染「智能分析失败」而非「智能分析完成」）
            # 与 MCP（`aggregate_analysis_sse` 置 `ok=False`）都能判对。
            yield ('__ERROR__', write_err or 'AI 未能产出任何报告内容（上游模型不可用）')
            return

        # 记忆沉淀
        try:
            from backend.services.stock_memory import record_analysis, extract_verdict_from_report
            all_text = ''
            for m in reversed(messages):
                if m.get('role') == 'assistant' and m.get('content'):
                    all_text = m['content']
                    break
            v, s, summ = extract_verdict_from_report(all_text)
            if summ:
                record_analysis(code, name, v, s, summ)
        except Exception:
            pass
