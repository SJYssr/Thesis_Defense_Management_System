<script setup lang="ts" generic="T extends object">
/** 同一行数据在宽屏按列排列，在窄屏按「标题、状态、详情、操作」阅读。 */
interface Column {
  field: string
  label: string
  width?: string
  placement?: 'title' | 'status' | 'wide' | 'actions'
}

defineProps<{
  label: string
  columns: Column[]
  rows: T[]
  rowKey?: keyof T
  empty?: string
  loading?: boolean
}>()
defineSlots<{
  [name: string]: (data: { row: T; index: number }) => unknown
}>()
function cellValue(row: T, field: string) {
  return row[field as keyof T] ?? '—'
}
</script>

<template>
  <div v-loading="loading" class="record-table" :aria-busy="!!loading">
    <table v-if="rows.length" :aria-label="label">
      <colgroup>
        <col v-for="column in columns" :key="column.field" :style="{ width: column.width }" />
      </colgroup>
      <thead><tr>
        <th v-for="column in columns" :key="column.field" scope="col" :class="column.placement">{{ column.label }}</th>
      </tr></thead>
      <tbody>
        <tr v-for="(row, index) in rows" :key="rowKey ? String(row[rowKey]) : index">
          <td v-for="column in columns" :key="column.field" :class="column.placement">
            <span v-if="!column.placement" class="field-label" aria-hidden="true">{{ column.label }}</span>
            <div class="field-content">
              <slot :name="column.field" :row="row" :index="index">{{ cellValue(row, column.field) }}</slot>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <div v-else class="empty-records" role="status">{{ loading ? '正在加载…' : empty || '暂无记录' }}</div>
  </div>
</template>

<style scoped>
.record-table { position: relative; container: records / inline-size; min-width: 0; color: var(--gx-text-body); }
table { width: 100%; table-layout: fixed; border-collapse: collapse; text-align: left; font-size: 13px; line-height: 1.65; }
th { background: var(--gx-surface-subtle); font-weight: 550; color: var(--gx-text-sub); padding: 11px 8px; }
th:first-child { border-radius: 10px 0 0 10px; }
th:last-child { border-radius: 0 10px 10px 0; }
td { padding: 16px 8px; border-bottom: 1px solid var(--gx-border); overflow-wrap: anywhere; vertical-align: middle; }
tr:last-child td { border: none; }
tbody tr:is(:hover, :focus-within) { background: var(--gx-surface-subtle); }
.field-label { display: none; }
.field-content { min-width: 0; }
.field-content :deep(.el-tag) {
  height: auto;
  min-height: 22px;
  max-width: 100%;
  padding-block: 2px;
  white-space: normal;
  line-height: 1.5;
  text-align: left;
}
.title { color: var(--gx-text-main); font-weight: 550; }
.title :deep(small) { display: block; color: var(--gx-text-sub); font-weight: 400; font-size: 12px; }
.actions, .status { text-align: center; }
.actions .field-content { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; justify-content: center; }
.actions :deep(.el-button) { margin: 0; font-size: 13px; min-height: 30px; }
.empty-records { text-align: center; color: var(--gx-text-sub); padding: 48px 10px; }
@container records (max-width: 870px) {
  table, tbody { display: block; }
  colgroup { display: none; }
  thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  tbody tr {
    display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px;
    align-items: center; padding-block: 18px;
  }
  tbody tr + tr { border-top: 1px solid var(--gx-border); }
  td { display: flex; align-items: baseline; gap: 12px; grid-column: 1/-1; padding: 0; border: 0; min-width: 0; }
  .field-label { display: block; width: 5.2em; color: var(--gx-text-sub); flex: none; }
  .field-content { flex: 1; }
  .title, .status { display: block; grid-column: 1; grid-row: 1; font-size: 15px; }
  .status { grid-column: 2; justify-self: end; max-width: 32cqw; font-size: 12px; }
  .actions { order: 1; }
  .actions .field-content { justify-content: flex-end; gap: 4px 14px; }
  .actions :deep(.el-button) { min-height: 36px; font-size: 14px; }
}
</style>
