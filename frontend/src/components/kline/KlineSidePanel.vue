<template>
  <div class="right-panel">
    <div class="side-tabs">
      <div class="side-tabs-bar">
        <button v-for="(v, i) in sideViews" :key="v.id" class="side-tab"
          :class="{ active: activeSideView === v.id }"
          :title="v.label + (i < 9 ? ' · Alt+' + (i + 1) : '')"
          @click="$emit('switchSideView', v.id)">
          <i class="fas" :class="v.icon"></i>
          <span>{{ v.label }}</span>
          <i v-if="v.condition()" class="side-tab-dot"></i>
        </button>
      </div>
      <div class="side-tabs-body">
        <Transition name="side-fade" mode="out-in">
          <div :key="activeSideView" class="side-view">
            <template v-if="activeSideView === 'quote'">
              <slot name="quote" />
            </template>
            <template v-if="activeSideView === 'smart'">
              <slot name="smart" />
            </template>
            <template v-if="activeSideView === 'backtest'">
              <slot name="backtest" />
            </template>
          </div>
        </Transition>
      </div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  sideViews: Array,
  activeSideView: String,
})
defineEmits(['switchSideView'])
</script>

<style scoped>
.right-panel { width: 330px; flex-shrink: 0; border-left: 1px solid var(--border); display: flex; flex-direction: column; background: var(--bg-secondary); overflow-y: auto; }
.side-tabs { display: flex; flex-direction: column; min-height: 0; flex: 1; }
.side-tabs-bar { display: flex; gap: 2px; padding: 6px 6px 4px; background: var(--bg-secondary); position: sticky; top: 0; z-index: 5; border-bottom: 1px solid var(--border); overflow-x: auto; overflow-y: hidden; flex-wrap: nowrap; flex-shrink: 0; }
.side-tabs-bar::-webkit-scrollbar { height: 4px; }
.side-tabs-bar::-webkit-scrollbar-thumb { background: rgba(77,107,254,.3); border-radius: 2px; }
.side-tabs-bar::-webkit-scrollbar-track { background: transparent; }
.side-tab { flex-shrink: 0; display: inline-flex; align-items: center; gap: 4px; padding: 5px 9px; border-radius: 8px; border: 1px solid transparent; background: transparent; color: var(--text2); font-size: 11px; font-weight: 500; cursor: pointer; white-space: nowrap; transition: all .15s; position: relative; }
.side-tab:hover { background: rgba(77,107,254,.08); color: var(--text); }
.side-tab.active { background: linear-gradient(135deg, #4d6bfe, #7d9bff); color: #fff; box-shadow: 0 2px 6px rgba(77,107,254,.35); }
.side-tab-dot { position: absolute; top: 3px; right: 3px; width: 5px; height: 5px; border-radius: 50%; background: #22c55e; font-size: 0; }
.side-tab.active .side-tab-dot { background: rgba(255,255,255,.85); }
.side-tabs-body { flex: 1; min-height: 0; overflow-y: auto; padding: 4px; }
.side-view { min-height: 100%; }
.side-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 48px 16px; color: var(--text3); font-size: 12px; }
.side-empty i { font-size: 26px; opacity: .5; }
.side-fade-enter-active, .side-fade-leave-active { transition: opacity .18s ease, transform .18s ease; }
.side-fade-enter-from { opacity: 0; transform: translateX(8px); }
.side-fade-leave-to { opacity: 0; transform: translateX(-8px); }
@media (max-width: 768px) {
  .right-panel { width: 100%; border-left: none; border-top: 1px solid var(--border); height: 40vh; }
  .side-tab span { display: none; }
  .side-tab { padding: 6px 10px; font-size: 13px; }
}
</style>
