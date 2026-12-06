// ══════════════════════════════════════════════════════════════
// 大盘看板纯计算函数（零依赖，可单测）
// 供 MarketHeatmap.vue / MarketBreadth.vue 使用
// ══════════════════════════════════════════════════════════════

// ── Squarified Treemap 布局 ──
// 输入 items: [{ value: number, data: any }]（value = 面积权重，如成交额）
// 输出 [{ x, y, w, h, data, _i }]，覆盖 [x, x+w] × [y, y+h] 区域
// 关键点（历史教训，勿改回）：
//   - 行厚方向 = 当前区域【短边】，块沿【长边】排列（单块/多块面积守恒）
//   - 行占比分母 = 【剩余待布局权重】remaining，不是全局 total（否则单块溢出）
export function squarify(items, x, y, w, h) {
  const total = items.reduce((s, it) => s + Math.max(it.value, 0), 0)
  if (total <= 0 || w <= 0 || h <= 0) return []
  const sorted = items.map((it, _i) => ({ ...it, _i })).sort((a, b) => b.value - a.value)
  const out = []
  let idx = 0, cx = x, cy = y, cw = w, ch = h
  let remaining = total
  while (idx < sorted.length) {
    const row = [sorted[idx]]
    idx++
    let rowSum = row[0].value
    while (idx < sorted.length) {
      const longEdge = Math.max(cw, ch), shortEdge = Math.min(cw, ch)
      const worst = worstRatio(row, rowSum, longEdge, shortEdge, remaining)
      const nw = worstRatio([...row, sorted[idx]], rowSum + sorted[idx].value, longEdge, shortEdge, remaining)
      if (nw > worst) break
      row.push(sorted[idx]); rowSum += sorted[idx].value; idx++
    }
    if (cw >= ch) {
      const rowH = ch * rowSum / remaining
      let bx = cx
      for (const it of row) {
        const bw = cw * it.value / rowSum
        out.push({ x: bx, y: cy, w: bw, h: rowH, data: it.data, _i: it._i })
        bx += bw
      }
      cy += rowH; ch -= rowH
    } else {
      const rowW = cw * rowSum / remaining
      let by = cy
      for (const it of row) {
        const bh = ch * it.value / rowSum
        out.push({ x: cx, y: by, w: rowW, h: bh, data: it.data, _i: it._i })
        by += bh
      }
      cx += rowW; cw -= rowW
    }
    remaining -= rowSum
  }
  return out
}

function worstRatio(row, rowSum, longEdge, shortEdge, remaining) {
  const thickness = rowSum / remaining * shortEdge
  let worst = 0
  for (const it of row) {
    const bw = longEdge * it.value / rowSum
    const r = Math.max(bw / thickness, thickness / bw)
    worst = Math.max(worst, r)
  }
  return worst
}

// ── 涨跌幅 → 9 级色阶（红涨绿跌，对齐 a-share-heatmap 语义）──
export function pctLevel(pct) {
  const n = Number(pct)
  // DM-121：NaN/undefined（数据缺失）→ 中性 lv5——原所有比较 false 落最深跌色 lv1，热力图误导为暴跌板块
  if (!Number.isFinite(n)) return 'lv5'
  if (n >= 7) return 'lv9'
  if (n >= 5) return 'lv8'
  if (n >= 3) return 'lv7'
  if (n > 0) return 'lv6'
  if (n === 0) return 'lv5'
  if (n > -3) return 'lv4'
  if (n > -5) return 'lv3'
  if (n > -7) return 'lv2'
  return 'lv1'
}

// ── Breadth Score 宽度评分（-100 ~ +100）──
// 涨跌比中心化（50% 为 0，±100 为极端）+ 涨跌家数差归一化，两者取均值
export function calcBreadthScore(up, down, flat) {
  const total = up + down + flat
  if (!total) return 0
  const upRatio = up / total
  const ratioScore = (upRatio - 0.5) * 200
  const diffScore = (up - down) / total * 100
  return Math.round((ratioScore + diffScore) / 2)
}

// 宽度评分 → 5 档区间标签
export function breadthLabel(score) {
  if (score <= -50) return '极弱'
  if (score <= -20) return '偏弱'
  if (score < 20) return '中性'
  if (score < 50) return '偏强'
  return '极强'
}
