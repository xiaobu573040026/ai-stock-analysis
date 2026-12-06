<!-- M85：「更多操作」按钮 —— 让「原本仅右键可达」的上下文菜单在触屏上有可见入口。
     放在带 `data-ctx-touch` 的行/卡内；点击即在所属行上合成 contextmenu（复用既有菜单）。
     样式在 assets/style.css `.ctx-more`（fine 指针隐藏 —— 桌面零视觉变化；coarse 恒显）。 -->
<template>
  <button type="button" class="ctx-more" aria-label="更多操作" title="更多操作"
          @click.stop="onClick" @dblclick.stop>
    <i class="fas fa-ellipsis-h"></i>
  </button>
</template>

<script setup>
import { openCtxFromButton } from '../utils/ctxTouch'
function onClick(e) { openCtxFromButton(e.currentTarget) }
</script>
