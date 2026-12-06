<!-- 商品页功能图标集：全部内联 SVG。
     为什么不用 `<i class="fas fa-*">`：本项目 FontAwesome 是裁剪版（woff2 缺字形），
     缺字形会渲染成空白方块，静态检查发现不了（CLAUDE.md 有记录）。
     这里只保留商品页真正用到的一组，尺寸/颜色/描边随主题。 -->
<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" :style="{ color: color || 'currentColor' }"
       :stroke="filled ? 'none' : 'currentColor'" :fill="filled ? 'currentColor' : 'none'"
       :stroke-width="strokeWidth" stroke-linecap="round" stroke-linejoin="round"
       class="ui-svg" aria-hidden="true">
    <path v-for="(d, i) in paths" :key="i" :d="d" />
  </svg>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 14 },
  color: { type: String, default: '' },
  strokeWidth: { type: [Number, String], default: 1.8 },
})

const UI = {
  search: ['M20 20l-3.6-3.6', 'M17.5 10.8a6.7 6.7 0 1 1-13.4 0 6.7 6.7 0 0 1 13.4 0z'],
  refresh: ['M20 12a8 8 0 1 1-2.6-5.9', 'M20 4v4.2h-4.2'],
  live: ['M12 7.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9z'],
  pause: ['M9.5 6.5v11', 'M14.5 6.5v11'],
  warn: ['M12 4.5 21 19.5H3z', 'M12 10v4.2', 'M12 17h.01'],
  up: ['M12 19V6', 'M6.5 11.5 12 6l5.5 5.5'],
  down: ['M12 5v13', 'M6.5 12.5 12 18l5.5-5.5'],
  chart: ['M4 19V5', 'M4 19h16', 'M7.5 15.5l3.5-4 3 2.5 4-6'],
  kline: ['M7 4v3.5', 'M7 16.5V20', 'M5 7.5h4v9H5z', 'M17 6v3', 'M17 15v3', 'M15 9h4v6h-4z'],
  spark: ['M3 15.5c2.5 0 3-6 5.5-6s3 9 5.5 9 3-7 6.5-7'],
  robot: ['M7.5 8.5h9a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2z', 'M12 4.5v4', 'M9.2 13h.01', 'M14.8 13h.01', 'M9.8 15.6h4.4'],
  copy: ['M9 9h9a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 18 21H9a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 9 9z', 'M6 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V6'],
  text: ['M5 6.5h14', 'M12 6.5V20', 'M8.5 20h7'],
  pointer: ['M7 4l11 7.5-4.8.9 2.6 5.1-2.2 1.1-2.6-5.1L7 17z'],
  inbox: ['M4 13.5 6.5 5h11L20 13.5', 'M4 13.5h4.5l1 2.5h5l1-2.5H20V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z'],
  filter: ['M4 5.5h16', 'M7 12h10', 'M10 18.5h4'],
  globe: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0z', 'M3.5 12h17', 'M12 3.5c2.4 2.3 3.6 5.2 3.6 8.5s-1.2 6.2-3.6 8.5c-2.4-2.3-3.6-5.2-3.6-8.5S9.6 5.8 12 3.5z'],
  scale: ['M12 4v16', 'M6 20h12', 'M4 9.5h16', 'M4 9.5 6.8 15h-5.6z', 'M20 9.5 22.8 15h-5.6z'],
  clock: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0z', 'M12 7.5V12l3 2'],
  target: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0z', 'M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0z'],
  ruler: ['M4 14.5 14.5 4l5.5 5.5L9.5 20z', 'M8 11l2 2', 'M11 8l2 2', 'M14 5l2 2'],
  layers: ['M12 3.5 21 8l-9 4.5L3 8z', 'M3 12.5 12 17l9-4.5', 'M3 16.5 12 21l9-4.5'],
  fire: ['M12 3c2.6 3.4 4.6 5.7 4.6 8.6a4.6 4.6 0 0 1-9.2 0c0-1.7.7-2.9 1.7-3.8.1 1.9.9 3 1.9 3 .1-3.1.3-5.3 1-7.8z'],
  grid: ['M4.5 4.5h6v6h-6z', 'M13.5 4.5h6v6h-6z', 'M4.5 13.5h6v6h-6z', 'M13.5 13.5h6v6h-6z'],
  info: ['M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0z', 'M12 10.5V16', 'M12 8h.01'],
}

const paths = computed(() => UI[props.name] || UI.info)
const filled = computed(() => props.name === 'live')
</script>

<style scoped>
.ui-svg { display: inline-block; vertical-align: -0.15em; flex: none; }
</style>
