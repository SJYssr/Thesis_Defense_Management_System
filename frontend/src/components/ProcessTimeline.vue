<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'

export interface LifecycleStep {
  key?: string
  stage?: string
  step_no?: number
  label?: string
  short_label?: string
  stage_cn?: string
  status: string
  status_cn: string
  done: boolean
  current?: boolean
  locked?: boolean
  overdue?: boolean
  route?: string
}

const props = withDefaults(defineProps<{
  timeline?: LifecycleStep[]
  steps?: LifecycleStep[]
  clickable?: boolean
}>(), {
  clickable: true,
})

const router = useRouter()

const FALLBACK_ROUTE: Record<string, string> = {
  SELECTION: '/student/topics',
  OPENING: '/student/opening',
  MIDTERM: '/student/midterm',
  FINAL: '/student/final',
  MATERIAL: '/student/material',
  DEFENSE: '/student/my-defense',
  ARCHIVE: '/student/my-archive',
}

const items = computed(() => {
  const raw = props.steps?.length ? props.steps : (props.timeline || [])
  return raw.map((item, idx) => {
    const key = item.key || item.stage || String(idx)
    return {
      key,
      stepNo: item.step_no ?? idx + 1,
      title: item.short_label || item.label || item.stage_cn || key,
      statusCn: item.status_cn,
      status: item.status,
      done: item.done,
      current: Boolean(item.current),
      locked: Boolean(item.locked),
      overdue: Boolean(item.overdue),
      route: item.route || FALLBACK_ROUTE[key],
    }
  })
})

function stateClass(item: { status: string; done: boolean; current: boolean; locked: boolean; overdue: boolean }) {
  if (item.done) return 'is-done'
  if (item.status === 'REJECTED' || item.status === 'RESUBMIT_REQUIRED' || item.overdue) return 'is-error'
  if (item.status === 'SUBMITTED' || item.status === 'PENDING') return 'is-pending'
  if (item.current) return 'is-current'
  if (item.locked) return 'is-locked'
  return 'is-wait'
}

function go(item: { route?: string }) {
  if (!props.clickable || !item.route) return
  router.push(item.route)
}
</script>

<template>
  <ol class="lifecycle-track">
    <li
      v-for="(item, idx) in items"
      :key="item.key"
      class="track-node"
      :class="[stateClass(item), { clickable: clickable && !!item.route }]"
    >
      <button
        type="button"
        class="node-btn"
        :disabled="!clickable || !item.route"
        @click="go(item)"
      >
        <span class="node-badge">
          <template v-if="item.done">✓</template>
          <template v-else>{{ item.stepNo }}</template>
        </span>
        <span class="node-title">{{ item.title }}</span>
        <span class="node-sub">{{ item.statusCn }}</span>
      </button>
      <span v-if="idx < items.length - 1" class="node-line" :class="{ filled: item.done }" aria-hidden="true" />
    </li>
  </ol>
</template>

<style scoped>
.lifecycle-track {
  list-style: none;
  margin: 0;
  padding: 4px 0 0;
  display: flex;
  align-items: flex-start;
  width: 100%;
  overflow-x: auto;
}

.track-node {
  position: relative;
  flex: 1;
  min-width: 82px;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.node-btn {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
  padding: 4px 6px;
  border: none;
  background: transparent;
  cursor: default;
  border-radius: 8px;
  transition: background-color 0.15s ease;
}

.track-node.clickable .node-btn {
  cursor: pointer;
}

.track-node.clickable .node-btn:hover {
  background: #f3f3ef;
}

.node-badge {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  border: 1.5px solid #d4d4cd;
  background: #ffffff;
  color: #71717a;
  transition: all 0.15s ease;
}

.node-title {
  font-size: 12.5px;
  font-weight: 600;
  color: #3f3f46;
  white-space: nowrap;
}

.node-sub {
  font-size: 11px;
  color: #71717a;
  white-space: nowrap;
}

.node-line {
  position: absolute;
  top: 16px;
  left: calc(50% + 16px);
  right: calc(-50% + 16px);
  height: 1.5px;
  background: #e6e6e1;
  z-index: 0;
}

.node-line.filled {
  background: #1b5e4a;
}

.track-node.is-done .node-badge {
  background: #1b5e4a;
  border-color: #1b5e4a;
  color: #ffffff;
}
.track-node.is-done .node-title { color: #18181b; }
.track-node.is-done .node-sub { color: #1b5e4a; }

.track-node.is-current .node-badge {
  background: #18181b;
  border-color: #18181b;
  color: #ffffff;
  box-shadow: 0 0 0 3px rgba(24, 24, 27, 0.1);
}
.track-node.is-current .node-title { color: #18181b; }
.track-node.is-current .node-sub { color: #18181b; font-weight: 500; }

.track-node.is-pending .node-badge {
  background: #fdf6e7;
  border-color: #c08a34;
  color: #925b0a;
}
.track-node.is-pending .node-sub { color: #925b0a; }

.track-node.is-error .node-badge {
  background: #fceef0;
  border-color: #b43c44;
  color: #9f2831;
}
.track-node.is-error .node-sub { color: #9f2831; }

.track-node.is-locked .node-badge {
  background: #fafaf8;
  border-color: #e6e6e1;
  color: #a1a1aa;
}
.track-node.is-locked .node-title,
.track-node.is-locked .node-sub {
  color: #a1a1aa;
}
</style>
