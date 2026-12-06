<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor"
       :stroke-width="strokeWidth" stroke-linecap="round" stroke-linejoin="round"
       :class="'app-icon' + (cls ? ' ' + cls : '')" aria-hidden="true">
    <!-- 蜡烛图（logo / K线） -->
    <template v-if="name === 'logo' || name === 'chart'">
      <path d="M9 5v4" /><rect x="6.5" y="5" width="5" height="7" rx="1.2" />
      <path d="M9 16v3" /><rect x="6.5" y="12" width="5" height="7" rx="1.2" />
      <path d="M17 3v2" /><rect x="14.5" y="3" width="5" height="9" rx="1.2" fill="currentColor" fill-opacity=".22" stroke="none" />
      <path d="M17 15v4" /><rect x="14.5" y="11" width="5" height="8" rx="1.2" />
      <path d="M2 21h20" />
    </template>
    <!-- 自选（书签） -->
    <template v-else-if="name === 'bookmark'">
      <path d="M19 21l-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
    </template>
    <!-- 大盘（地球） -->
    <template v-else-if="name === 'globe'">
      <circle cx="12" cy="12" r="10" />
      <path d="M2 12h20" />
      <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
    </template>
    <!-- 选股（磁铁） -->
    <template v-else-if="name === 'magnet'">
      <path d="M6 15l-4-4 6.75-6.77a7.79 7.79 0 0 1 11 11L13 22l-4-4 6.39-6.36a2.14 2.14 0 0 0-3-3L6 15z" />
      <path d="m5 8 4 4" /><path d="m12 5 4 4" />
    </template>
    <!-- AI 分析（CPU 芯片） -->
    <template v-else-if="name === 'ai'">
      <rect x="4" y="4" width="16" height="16" rx="2" />
      <rect x="9" y="9" width="6" height="6" />
      <path d="M9 1v3M15 1v3M9 20v3M15 20v3M1 9h3M1 15h3M20 9h3M20 15h3" />
    </template>
    <!-- 交易计算（计算器） -->
    <template v-else-if="name === 'calculator'">
      <rect x="4" y="2" width="16" height="20" rx="2" />
      <path d="M8 6h8" /><path d="M8 11h.01M12 11h.01M16 11h.01M8 15h.01M12 15h.01M16 15h.01M8 19h.01M12 19h.01M16 19h.01" />
    </template>
    <!-- 数据源（数据库） -->
    <template v-else-if="name === 'database'">
      <ellipse cx="12" cy="5" rx="9" ry="3" />
      <path d="M3 5v14a9 3 0 0 0 18 0V5" />
      <path d="M3 12a9 3 0 0 0 18 0" />
    </template>
    <!-- 时间（时钟） -->
    <template v-else-if="name === 'clock'">
      <circle cx="12" cy="12" r="10" />
      <path d="M12 6v6l4 2" />
    </template>
    <!-- 网络正常（WiFi） -->
    <template v-else-if="name === 'wifi'">
      <path d="M5 13a10 10 0 0 1 14 0" />
      <path d="M8.5 16.5a5 5 0 0 1 7 0" />
      <path d="M2 8.82a15 15 0 0 1 20 0" />
      <path d="M12 20h.01" />
    </template>
    <!-- 网络异常（WiFi 断开） -->
    <template v-else-if="name === 'wifi-off'">
      <path d="M5 13a10 10 0 0 1 14 0" />
      <path d="M8.5 16.5a5 5 0 0 1 7 0" />
      <path d="M2 8.82a15 15 0 0 1 20 0" />
      <path d="M2 2l20 20" />
    </template>
    <!-- 后端（服务器） -->
    <template v-else-if="name === 'server'">
      <rect x="2" y="2" width="20" height="8" rx="2" />
      <rect x="2" y="14" width="20" height="8" rx="2" />
      <path d="M6 6h.01M6 18h.01" />
    </template>
    <!-- 智能分析（闪电，快捷） -->
    <template v-else-if="name === 'zap'">
      <path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z" />
    </template>
    <!-- 加载中（旋转圆弧） -->
    <template v-else-if="name === 'loading'">
      <path d="M21 12a9 9 0 1 1-6.22-8.56" />
    </template>
    <!-- 用量（柱状图） -->
    <template v-else-if="name === 'chart-bar'">
      <path d="M3 3v18h18" />
      <path d="M7 16v-5M12 16V8M17 16v-9" />
    </template>
    <!-- 设置（滑杆） -->
    <template v-else-if="name === 'sliders'">
      <path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3" />
      <path d="M1 14h6M9 8h6M17 16h6" />
    </template>
    <!-- 导出（下载） -->
    <template v-else-if="name === 'download'">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <path d="M7 10l5 5 5-5" /><path d="M12 15V3" />
    </template>
    <!-- 复制 -->
    <template v-else-if="name === 'copy'">
      <rect x="9" y="9" width="13" height="13" rx="2" />
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </template>
    <!-- 重新生成（旋转） -->
    <template v-else-if="name === 'rotate'">
      <path d="M21 12a9 9 0 1 1-2.64-6.36" />
      <path d="M21 3v6h-6" />
    </template>
    <!-- 放大 -->
    <template v-else-if="name === 'expand'">
      <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" />
    </template>
    <!-- 点赞 -->
    <template v-else-if="name === 'thumbs-up'">
      <path d="M7 10v12M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
    </template>
    <!-- 点踩 -->
    <template v-else-if="name === 'thumbs-down'">
      <path d="M17 14V2M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
    </template>
    <!-- 搜索 -->
    <template v-else-if="name === 'search'">
      <circle cx="11" cy="11" r="8" />
      <path d="m21 21-4.35-4.35" />
    </template>
    <!-- 信号监测（雷达） -->
    <template v-else-if="name === 'radar'">
      <path d="M19.07 4.93A10 10 0 0 0 6.99 3.34" />
      <path d="M4 6h.01" /><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35" />
      <path d="M16.24 7.76A6 6 0 1 0 8.23 16.67" />
      <path d="M12 18h.01" /><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67" />
      <circle cx="12" cy="12" r="2" />
      <path d="m13.41 10.59 5.66-5.66" />
    </template>
    <!-- 策略自进化（DNA 双螺旋） -->
    <template v-else-if="name === 'dna'">
      <path d="M5 3c0 4 14 4 14 8s-14 4-14 8" />
      <path d="M19 3c0 4-14 4-14 8s14 4 14 8" />
      <path d="M7.5 6h9" /><path d="M5.5 10h13" />
      <path d="M5.5 14h13" /><path d="M7.5 18h9" />
    </template>
    <!-- 帮助（书本） -->
    <template v-else-if="name === 'book'">
      <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
      <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
    </template>
    <!-- 星星 -->
    <template v-else-if="name === 'star'">
      <path d="m12 2 3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z" />
    </template>
    <!-- MCP 服务（中央枢纽 + 三个工具节点 + 外环） -->
    <template v-else-if="name === 'mcp'">
      <!-- 外环：协议边界 -->
      <circle cx="12" cy="12" r="9.4" stroke-opacity=".32" />
      <!-- 中心枢纽：实心 -->
      <circle cx="12" cy="12" r="3.1" fill="currentColor" stroke="none" />
      <!-- 三根连线：中心 → 各节点（短而粗，小尺寸不断线） -->
      <path d="M12 8.6V6.9M14.7 13.6l1.5 1.6M9.3 13.6l-1.5 1.6" />
      <!-- 三个工具节点：方块（4.2 见方，15px 下≈2.6px 可辨） -->
      <rect x="9.9" y="2.4" width="4.2" height="4.2" rx="1.2" fill="currentColor" fill-opacity=".2" />
      <rect x="16.4" y="16.4" width="4.2" height="4.2" rx="1.2" fill="currentColor" fill-opacity=".2" />
      <rect x="3.4" y="16.4" width="4.2" height="4.2" rx="1.2" fill="currentColor" fill-opacity=".2" />
    </template>
    <!-- 交易记录（文件） -->
    <template v-else-if="name === 'file'">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6" />
    </template>
    <!-- 盘前资讯（报纸） -->
    <template v-else-if="name === 'news'">
      <path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-4 0V8" />
      <path d="M18 14H9" /><path d="M18 18H9" /><path d="M22 4v12" />
    </template>
    <!-- 大宗商品（金币） -->
    <template v-else-if="name === 'coins'">
      <ellipse cx="9" cy="7" rx="6" ry="3" />
      <path d="M3 7v5c0 1.7 2.7 3 6 3s6-1.3 6-3V7" />
      <path d="M9 15v2c0 1.7 2.7 3 6 3s6-1.3 6-3v-5" />
      <ellipse cx="15" cy="12" rx="6" ry="3" />
    </template>
    <!-- A股市场（地标/大厦） -->
    <template v-else-if="name === 'landmark'">
      <path d="M3 21h18" />
      <path d="M5 21V10" /><path d="M9 21V10" /><path d="M15 21V10" /><path d="M19 21V10" />
      <path d="M2 10h20" />
      <path d="m12 2 8 5H4l8-5z" />
    </template>
  </svg>
</template>

<script setup>

const props = defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 14 },
  strokeWidth: { type: [Number, String], default: 2 },
  cls: { type: String, default: '' }
})
// 确保 name 是响应式传入（直接解构 props 即可）
</script>

<style scoped>
.app-icon {
  flex-shrink: 0;
  vertical-align: -0.15em;
  display: inline-block;
}
.app-spin {
  animation: app-icon-spin 0.8s linear infinite;
}
@keyframes app-icon-spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
</style>
