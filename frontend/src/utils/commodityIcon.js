/**
 * 大宗商品图标系统（内联 SVG，不依赖 FontAwesome）
 *
 * 为什么不用 fa-*：本项目 FontAwesome 是**裁剪版**（CSS 有 class、woff2 缺字形），
 * 缺字形会渲染成空白方块而且静态检查发现不了（CLAUDE.md 里有血泪记录）。
 * 商品页需要「每个品种一个图标」+「每个功能项一个图标」，用内联 SVG 100% 可控：
 * 尺寸、颜色、描边宽度都能随主题走，也不受字体子集影响。
 *
 * 用法：
 *   import { iconOf, groupIcon, SHAPES } from '../utils/commodityIcon'
 *   iconOf('hf_GC')  // → { shape:'bar', color:'#f5a524', paths:[...] }
 */

/* 14 种形状（24×24 viewBox，stroke=currentColor，fill=none） */
export const SHAPES = {
  // 金条：两块叠放
  bar: [
    'M3.5 13.5h9a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1z',
    'M9.5 6.5h10a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-10a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1z',
  ],
  // 环形/银币
  coin: [
    'M19 12a7 7 0 1 1-14 0 7 7 0 0 1 14 0z',
    'M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z',
  ],
  // 油滴
  drop: ['M12 3.2c3.6 4.2 6 6.9 6 10.1a6 6 0 0 1-12 0c0-3.2 2.4-5.9 6-10.1z'],
  // 火焰（天然气）
  flame: ['M12 3c2.6 3.4 4.6 5.7 4.6 8.6a4.6 4.6 0 0 1-9.2 0c0-1.7.7-2.9 1.7-3.8.1 1.9.9 3 1.9 3 .1-3.1.3-5.3 1-7.8z'],
  // 油桶
  barrel: ['M6.5 4.5h11a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1z', 'M5.5 9.5h13', 'M5.5 15.5h13'],
  // 气罐
  tank: ['M6.5 8.5h11a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1z', 'M12 3.5v5', 'M9.5 5.5h5'],
  // 金属锭（等轴立方）
  cube: ['M12 3.2 19 7.4v9.2L12 20.8 5 16.6V7.4z', 'M12 3.2 19 7.4 12 11.6 5 7.4z', 'M12 11.6v9.2'],
  // 钢卷
  coil: ['M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0z', 'M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0z', 'M12 4v3.5'],
  // 矿石堆
  ore: ['M3.5 16.5 8 8.5l4.5 3 3-4.5 5 9.5z', 'M3.5 16.5h17', 'M7 20h10'],
  // 化工烧瓶
  flask: ['M9 3.5h6', 'M10 3.5v4.6L5.6 17a2.2 2.2 0 0 0 2 3.2h8.8a2.2 2.2 0 0 0 2-3.2L14 8.1V3.5', 'M7.6 14.5h8.8'],
  // 麦穗
  wheat: [
    'M12 21V7.5',
    'M12 8.4c-2.8 0-3.9-2-3.9-3.9 2.8 0 3.9 2 3.9 3.9z',
    'M12 8.4c2.8 0 3.9-2 3.9-3.9-2.8 0-3.9 2-3.9 3.9z',
    'M12 14.2c-2.8 0-3.9-2-3.9-3.9 2.8 0 3.9 2 3.9 3.9z',
    'M12 14.2c2.8 0 3.9-2 3.9-3.9-2.8 0-3.9 2-3.9 3.9z',
  ],
  // 豆荚
  bean: ['M9.4 4.6a4.6 3.7 0 1 1-6.5 6.5 4.6 3.7 0 0 1 6.5-6.5z', 'M20.9 12.9a4.6 3.7 0 1 1-6.5 6.5 4.6 3.7 0 0 1 6.5-6.5z'],
  // 棉桃
  cotton: ['M12 4.6a4 4 0 0 1 4 4 3.6 3.6 0 0 1-1.4 2.8H9.4A3.6 3.6 0 0 1 8 8.6a4 4 0 0 1 4-4z', 'M12 11.4V21', 'M9 18.4l3 2.6 3-2.6'],
  // 活畜
  cattle: ['M4.4 9.2 6.6 6l2.8 1.9h5.2L17.4 6l2.2 3.2v3.6a4 4 0 0 1-4 4H8.4a4 4 0 0 1-4-4z', 'M9.2 16.8V21', 'M14.8 16.8V21', 'M9.6 11.2h.01', 'M14.4 11.2h.01'],
  // 路面（沥青）
  road: ['M5 21 8.2 3.4h7.6L19 21', 'M12 5v3', 'M12 11v3', 'M12 17v3'],
}

/* 每个品种 [形状, 颜色] —— 颜色按品类区分，一眼能认 */
export const CMD_ICON = {
  // 贵金属
  hf_GC: ['bar', '#eab308'], nf_AU0: ['bar', '#f59e0b'], gds_PT9995: ['coin', '#38bdf8'],
  hf_SI: ['coin', '#94a3b8'], nf_AG0: ['coin', '#cbd5e1'],
  // 能源
  hf_CL: ['drop', '#166534'], hf_OIL: ['drop', '#15803d'], nf_SC0: ['drop', '#22c55e'],
  hf_NG: ['flame', '#f97316'],
  hf_HO: ['barrel', '#b45309'], nf_FU0: ['barrel', '#b45309'], nf_LU0: ['barrel', '#d97706'],
  nf_BU0: ['road', '#3f3f46'], nf_PG0: ['tank', '#0891b2'], nf_NR0: ['cube', '#65a30d'],
  // 基本金属
  hf_HG: ['cube', '#d97706'], nf_CU0: ['cube', '#f59e0b'], nf_BC0: ['cube', '#b45309'],
  nf_AL0: ['cube', '#cbd5e1'], nf_ZN0: ['cube', '#94a3b8'], nf_PB0: ['cube', '#6b7280'],
  nf_NI0: ['cube', '#22d3ee'], nf_SN0: ['cube', '#a3a3a3'], nf_AO0: ['cube', '#fca5a5'],
  // 黑色系
  nf_RB0: ['coil', '#475569'], nf_HC0: ['coil', '#64748b'], nf_SS0: ['coil', '#94a3b8'],
  nf_I0: ['ore', '#78350f'], nf_J0: ['ore', '#1f2937'], nf_JM0: ['ore', '#374151'],
  nf_SF0: ['cube', '#7c3aed'], nf_SM0: ['cube', '#8b5cf6'],
  // 化工
  nf_TA0: ['flask', '#8b5cf6'], nf_MA0: ['flask', '#a855f7'], nf_L0: ['flask', '#7c3aed'],
  nf_PP0: ['flask', '#9333ea'], nf_V0: ['flask', '#6d28d9'], nf_EG0: ['flask', '#c084fc'],
  nf_EB0: ['flask', '#a21caf'], nf_SA0: ['flask', '#0ea5e9'], nf_FG0: ['flask', '#38bdf8'],
  nf_UR0: ['flask', '#06b6d4'], nf_PF0: ['flask', '#8b5cf6'],
  // 农产品
  hf_C: ['wheat', '#ca8a04'], hf_S: ['bean', '#a16207'], hf_W: ['wheat', '#d97706'],
  hf_BO: ['drop', '#eab308'], hf_SM: ['bean', '#92400e'], hf_CT: ['cotton', '#e5e7eb'],
  hf_KC: ['bean', '#78350f'], hf_CC: ['bean', '#7c2d12'], hf_OJ: ['drop', '#f59e0b'],
  hf_LE: ['cattle', '#b45309'],
  nf_A0: ['bean', '#a16207'], nf_B0: ['bean', '#ca8a04'], nf_C0: ['wheat', '#eab308'],
  nf_CS0: ['wheat', '#facc15'], nf_M0: ['bean', '#a16207'], nf_Y0: ['drop', '#fbbf24'],
  nf_P0: ['drop', '#f59e0b'], nf_OI0: ['drop', '#facc15'], nf_RM0: ['bean', '#84cc16'],
  nf_RS0: ['bean', '#65a30d'], nf_SR0: ['cube', '#f472b6'], nf_CF0: ['cotton', '#e5e7eb'],
  nf_CY0: ['cotton', '#f1f5f9'], nf_JD0: ['coin', '#fbbf24'], nf_AP0: ['coin', '#ef4444'],
  nf_CJ0: ['coin', '#b91c1c'], nf_RR0: ['wheat', '#d4d4d8'],
}

/* 分组图标（分组 chip 用） */
export const GROUP_ICON = {
  贵金属: ['bar', '#eab308'],
  能源: ['drop', '#22c55e'],
  基本金属: ['cube', '#f59e0b'],
  黑色系: ['coil', '#64748b'],
  化工: ['flask', '#8b5cf6'],
  农产品: ['wheat', '#ca8a04'],
}

const FALLBACK = ['cube', '#94a3b8']

/** 取某品种的图标定义 */
export function iconOf(code, group) {
  const hit = CMD_ICON[code]
  if (hit) return { shape: hit[0], color: hit[1], paths: SHAPES[hit[0]] || SHAPES.cube }
  if (group && GROUP_ICON[group]) {
    const g = GROUP_ICON[group]
    return { shape: g[0], color: g[1], paths: SHAPES[g[0]] || SHAPES.cube }
  }
  return { shape: FALLBACK[0], color: FALLBACK[1], paths: SHAPES[FALLBACK[0]] }
}

/** 取分组图标定义 */
export function groupIcon(group) {
  const g = GROUP_ICON[group] || FALLBACK
  return { shape: g[0], color: g[1], paths: SHAPES[g[0]] || SHAPES.cube }
}
