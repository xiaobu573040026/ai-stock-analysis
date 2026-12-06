import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/', redirect: '/favorites' },
  { path: '/favorites', name: 'Favorites', component: () => import('../views/FavoritesView.vue'), meta: { title: '自选股票', icon: 'fa-star' } },
  { path: '/market', name: 'Market', component: () => import('../views/MarketView.vue'), meta: { title: '大盘分析', icon: 'fa-chart-pie' } },
  { path: '/astock', name: 'AStock', component: () => import('../views/AStockView.vue'), meta: { title: 'A股市场', icon: 'fa-landmark' } },
  { path: '/kline', name: 'Kline', component: () => import('../views/KlineView.vue'), meta: { title: 'K线图表', icon: 'fa-chart-area' } },
  { path: '/similar', name: 'Similar', component: () => import('../views/SimilarView.vue'), meta: { title: '找同类股', icon: 'search' } },
  { path: '/selection', name: 'Selection', component: () => import('../views/SelectionView.vue'), meta: { title: '智能选股', icon: 'fa-bullseye' } },
  { path: '/commodity', name: 'Commodity', component: () => import('../views/CommodityView.vue'), meta: { title: '大宗商品', icon: 'fa-coins' } },
  { path: '/analysis', name: 'Analysis', component: () => import('../views/AnalysisView.vue'), meta: { title: 'AI智能分析', icon: 'fa-robot' } },
  { path: '/trading', name: 'Trading', component: () => import('../views/TradingView.vue'), meta: { title: '交易计算', icon: 'fa-chart-line' } },
  { path: '/premarket', name: 'PreMarket', component: () => import('../views/PreMarketView.vue'), meta: { title: '盘前资讯', icon: 'fa-newspaper' } },
  { path: '/monitor', name: 'Monitor', component: () => import('../views/MonitorView.vue'), meta: { title: '信号监测', icon: 'fa-satellite-dish' } },
  { path: '/help', name: 'Help', component: () => import('../views/HelpView.vue'), meta: { title: '帮助中心', icon: 'fa-book' } },
  { path: '/evolve', name: 'Evolve', component: () => import('../views/EvolveView.vue'), meta: { title: '策略进化', icon: 'dna' } },
  { path: '/mcp', name: 'Mcp', component: () => import('../views/McpView.vue'), meta: { title: 'MCP 服务', icon: 'zap' } },
  // DM-101：catch-all 404（原无兜底路由，未知路径白屏死链）
  { path: '/:pathMatch(.*)*', redirect: '/favorites' }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// DM-101：路由守卫应用 meta.title（原定义了 title 但从未设置 document.title）
router.afterEach((to) => {
  const t = to.meta?.title
  document.title = t ? `${t} - 智能股票分析` : '智能股票分析'
})

export default router
