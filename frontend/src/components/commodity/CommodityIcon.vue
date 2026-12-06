<!-- 商品品种图标：内联 SVG（不依赖 FontAwesome 字形子集） -->
<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" :style="{ color }"
       stroke="currentColor" :stroke-width="strokeWidth" stroke-linecap="round" stroke-linejoin="round"
       class="cmd-svg" aria-hidden="true">
    <path v-for="(d, i) in paths" :key="i" :d="d" />
  </svg>
</template>

<script setup>
import { computed } from 'vue'
import { iconOf } from '../../utils/commodityIcon'

const props = defineProps({
  code: { type: String, default: '' },
  group: { type: String, default: '' },
  size: { type: [Number, String], default: 16 },
  strokeWidth: { type: [Number, String], default: 1.7 },
  /** 指定颜色时覆盖品种默认色 */
  tint: { type: String, default: '' },
})
const def = computed(() => iconOf(props.code, props.group))
const paths = computed(() => def.value.paths)
const color = computed(() => props.tint || def.value.color)
</script>

<style scoped>
.cmd-svg { display: inline-block; vertical-align: -0.18em; flex: none; }
</style>
