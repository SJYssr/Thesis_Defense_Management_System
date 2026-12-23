<script setup lang="ts">
defineProps<{ percent: number }>()
</script>

<template>
  <div class="completion" role="progressbar" aria-label="毕业进度" :aria-valuenow="percent" :style="{ '--portion': percent + '%' }">
    <strong>{{ percent }}%</strong><small>完成度</small>
  </div>
</template>

<style scoped>
.completion {
  --size: 124px;
  position: relative; isolation: isolate; flex: none; width: var(--size); height: var(--size);
  border-radius: 50%; display: grid; align-content: center; justify-items: center;
  background: conic-gradient(var(--gx-iris) var(--portion), var(--gx-wash) 0);
}
.completion::before {
  content: ''; position: absolute; inset: 6%; z-index: -1; border-radius: 50%; background: white;
}
.completion strong { font-size: calc(var(--size) * .235); line-height: 1.4; color: var(--gx-text-main); }
.completion small { font-weight: 500; color: var(--gx-text-sub); }
@media (max-width: 1160px) {
  .completion { --size: 98px; }
}
@media (max-width: 700px) {
  .completion { --size: 76px; }
  .completion small { display: none; }
}
</style>
