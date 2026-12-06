<script setup>
import { ref, onErrorCaptured } from 'vue'

const error = ref(null)
const info = ref('')

onErrorCaptured((err, instance, infoStr) => {
  error.value = err
  info.value = infoStr
  return false // Prevent error from propagating
})

function retry() {
  error.value = null
  info.value = ''
}
</script>

<template>
  <div v-if="error" class="error-boundary">
    <div class="error-icon">!</div>
    <div class="error-message">{{ error.message || '组件渲染出错' }}</div>
    <button class="error-retry" @click="retry">重试</button>
  </div>
  <slot v-else />
</template>

<style scoped>
.error-boundary {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 2rem;
  gap: 0.75rem;
  color: var(--color-text-secondary, #666);
}
.error-icon {
  width: 48px; height: 48px;
  border-radius: 50%;
  background: var(--color-danger, #ff4d4f);
  color: white;
  display: flex; align-items: center; justify-content: center;
  font-size: 1.5rem; font-weight: bold;
}
.error-message { font-size: 0.9rem; text-align: center; }
.error-retry {
  padding: 0.4rem 1.2rem;
  border: 1px solid var(--color-border, #ddd);
  border-radius: 6px;
  background: var(--color-bg-primary, #fff);
  cursor: pointer;
}
</style>
