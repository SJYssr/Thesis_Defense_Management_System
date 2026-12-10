<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { aiApi } from '@/api/common'

const props = defineProps<{
  fields: Record<string, string>
  fieldLabels?: Record<string, string>
  disabled?: boolean
  size?: 'small' | 'default'
}>()

const emit = defineEmits<{
  (e: 'apply-fix', fixedFields: Record<string, string>): void
}>()

const visible = ref(false)
const activeTab = ref<'result' | 'spec'>('result')
const checking = ref(false)
const result = ref<any>(null)
const spec = ref<any>(null)

async function ensureSpec() {
  if (spec.value) return
  try {
    const res = await aiApi.terminologySpec()
    spec.value = res.data?.spec || null
  } catch { /* 静默 */ }
}

async function runCheck() {
  visible.value = true
  activeTab.value = 'result'
  checking.value = true
  try {
    const [checkRes] = await Promise.all([
      aiApi.terminologyCheck({ fields: props.fields, field_labels: props.fieldLabels }),
      ensureSpec(),
    ])
    result.value = checkRes.data
  } catch { /* 已提示 */ }
  finally { checking.value = false }
}

function applyAllFixes() {
  if (!result.value?.fixed_fields) return
  emit('apply-fix', result.value.fixed_fields)
  ElMessage.success(`已一键规范修正 ${result.value.auto_fixable_count} 处专业术语与英文大小写`)
  visible.value = false
}
</script>

<template>
  <el-button :size="size || 'default'" plain :disabled="disabled" :loading="checking" @click="runCheck">
    术语大小写校验
  </el-button>

  <el-dialog v-model="visible" title="毕业设计专业术语及英文大小写规范校验" width="min(720px, 95vw)" append-to-body>
    <el-tabs v-model="activeTab">
      <el-tab-pane label="当前文本校验结果" name="result">
        <div v-loading="checking" style="min-height: 140px">
          <template v-if="result">
            <el-alert
              v-if="result.passed"
              type="success"
              :closable="false"
              show-icon
              title="校验通过！未发现英文大小写错误或专业术语概念误用。"
            />
            <template v-else>
              <div class="summary-bar">
                <span>共检出 <b>{{ result.issue_count }}</b> 处规范提醒（其中 <b>{{ result.auto_fixable_count }}</b> 处支持一键修正）</span>
                <el-button v-if="result.auto_fixable_count > 0" type="primary" size="small" @click="applyAllFixes">
                  一键修正全部大小写与规范词
                </el-button>
              </div>
              <el-table :data="result.issues" size="small" max-height="360">
                <el-table-column prop="field_label" label="所在栏目" width="135" />
                <el-table-column label="原文" width="120">
                  <template #default="{ row }"><code class="bad">{{ row.original }}</code></template>
                </el-table-column>
                <el-table-column label="规范写法" width="125">
                  <template #default="{ row }"><code class="good">{{ row.suggestion }}</code></template>
                </el-table-column>
                <el-table-column prop="message" label="规范说明" min-width="220" />
              </el-table>
            </template>
          </template>
        </div>
      </el-tab-pane>

      <el-tab-pane label="校标专业术语速查表" name="spec">
        <div v-if="spec" class="spec-body">
          <div v-for="sec in spec.sections" :key="sec.title" class="spec-sec">
            <h4>{{ sec.title }}</h4>
            <div v-for="item in sec.items" :key="item.category" class="spec-row">
              <span class="spec-cat">{{ item.category }}：</span>
              <span class="spec-terms">{{ item.terms.join('、') }}</span>
            </div>
          </div>
        </div>
      </el-tab-pane>
    </el-tabs>
    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.summary-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; font-size: 13px; color: #3f3f46; }
.bad { background: #fef2f2; color: #b91c1c; padding: 1px 6px; border-radius: 4px; font-size: 12px; }
.good { background: #ecfdf5; color: #15803d; padding: 1px 6px; border-radius: 4px; font-size: 12px; font-weight: 600; }
.spec-body { max-height: 400px; overflow-y: auto; padding-right: 4px; }
.spec-sec { margin-bottom: 14px; }
.spec-sec h4 { margin: 0 0 6px; font-size: 13.5px; color: #1b5e4a; }
.spec-row { font-size: 12.5px; line-height: 1.75; color: #3f3f46; margin-bottom: 3px; }
.spec-cat { font-weight: 600; color: #18181b; }
</style>
