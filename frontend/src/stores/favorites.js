import { defineStore } from 'pinia'
import api from '../api'
// T163：停牌/未开盘（尚无成交）判据的单一真相源——列表行与详情面板共用，杜绝两处各写一份漂移
// T276：残值价（零成交 ∧ 数据日 > 15 天）同源判据——列表行与监控列表共用
import { isNoTrade, isStaleQuote } from '../utils/quoteState'

export const useFavoritesStore = defineStore('favorites', {
  state: () => ({
    list: [],
    indices: {}
  }),
  actions: {
    async load() {
      const data = await api('/api/favorites')
      // M34：区分「加载失败」与「真·无自选」——api() 失败恒 resolve `{error}`（不 reject），
      //   旧实现 `this.list = data.favorites || []` 把后端故障静默渲染成空列表，
      //   与"确实没有自选"在 UI 上逐字相同（假空态）。
      //   现在：失败时**不覆盖** this.list（保留旧数据 / 首次仍为空），把错误交给调用方展示。
      if (!data || data.error || !Array.isArray(data.favorites)) {
        return { ok: false, error: (data && data.error) || '自选列表接口未返回数据（服务故障或不可达）' }
      }
      this.list = data.favorites
      return { ok: true, count: this.list.length }
    },
    async add(code, name, remark, group) {
      return await api('/api/favorites/add', {
        method: 'POST',
        body: JSON.stringify({ code, name, remark, group: group || '默认组' })
      })
    },
    async remove(code) {
      return await api('/api/favorites/remove', {
        method: 'POST',
        body: JSON.stringify({ code })
      })
    },
    async refreshPrices() {
      const data = await api('/api/favorites/prices')
      // M17：显式区分成功/失败。原实现仅在 `data.prices` 存在时才更新，
      //   而请求失败时 api() 返回 `{error}`（无 .prices）→ 静默跳过、列表保留旧价，
      //   调用方却无从得知失败 → 会把"刷新时间"前移（时间戳误导）。
      //   现改为返回结果对象，由调用方决定是否推进时间戳 / 提示。
      if (!data || data.error || !data.prices) {
        return { ok: false, error: (data && data.error) || '价格接口未返回数据（数据源故障或服务不可达）' }
      }
      this.list.forEach(f => {
        const p = data.prices[f.code]
        if (p) {
          f._price = p.price
          f._change = p.change
          // DM-102：涨跌幅单独映射（原 _change 是涨跌额，列表却当百分比显示）
          f._changePct = p.changePercent
          f._volume = p.volume || 0
          f._mcap = p.market_cap || 0
          f.industry = p.industry || f.industry || ''
          f.turnover = p.turnover || 0
          f.last_update = p.time
          // 名称兜底：接口 name 为空时保留旧名，再兜底为代码（防列表名称空白）
          f.name = p.name || f.name || f.code
          // T163：停牌/未开盘（有价但五字段全 0）→ 列表行标记为「尚无成交」，
          //   涨跌幅不适用（原列表行径直渲 +0.00%，与真实平盘逐字同形 = 误导）。
          f._noTrade = isNoTrade(p)
          // T276：残值价 = 零成交 ∧ 个股数据日距今 > 15 天（后端 `favorites/prices`
          //   只对零成交股下发 `data_date`；正常股无该键 ⇒ 判据自动 false，零成本）。
          //   同一判据同时供 FavoritesView 列表行与 MonitorView 列表行消费。
          f._dataDate = p.data_date || ''
          f._staleQuote = isStaleQuote(p, f._dataDate)
        }
      })
      if (data.indices) this.indices = data.indices
      // M17：数据时间来源改用后端汇总时刻（同源透传，favorites.py:235-237），
      //   不再让前端用本地时刻冒充"数据刷新时间"。
      return { ok: true, updated: data.updated || '', data_date: data.data_date || '' }
    }
  }
})
