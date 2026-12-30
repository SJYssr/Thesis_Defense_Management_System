<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { layoutApi, layoutScopes, layoutTargets, type LayoutRule, type LayoutScope, type LayoutTarget, type Standard } from '@/api/layout'

const scope = ref<LayoutScope>('thesis')
const visible = ref(false)
const loading = ref(false)
const failed = ref(false)
const saving = ref(false)
const feedback = ref('')
const start = ref('')
const margins = {
  top: '上边距', bottom: '下边距', left: '左边距', right: '右边距',
  header: '页眉距边界', footer: '页脚距边界', width: '纸张宽度', height: '纸张高度', gutter: '装订线',
}
const paragraphs = [
  { key: 'indent', label: '首行缩进', unit: 'indent_unit', option: 'char', name: '字符' },
  { key: 'before', label: '段前间距', unit: 'before_unit', option: 'line', name: '行' },
  { key: 'after', label: '段后间距', unit: 'after_unit', option: 'line', name: '行' },
] as const
const pairedFields = ['spacing', 'indent', 'before', 'after'] as const
const numericFields = ['size', ...pairedFields, ...Object.keys(margins) as (keyof typeof margins)[]] as const
const expanded = ref(new Set<LayoutTarget>())
const draft = ref<Standard>({ source: '', version: '', rules: [], active: false })
const dirty = computed(() => !!start.value && JSON.stringify(draft.value) !== start.value)
let sequence = 0

function reset(data: Standard | null) {
  const targets = Object.keys(layoutTargets) as LayoutTarget[]
  draft.value = {
    source: data?.source || '', version: data?.version || '', revision: data?.revision, active: data?.active || false,
    rules: targets.map(target => ({ target, clause: '', ...data?.rules.find(r => r.target === target) })),
  }
  expanded.value = new Set(['body', ...(data?.rules.map(r => r.target) || [])])
  start.value = JSON.stringify(draft.value)
  feedback.value = ''
}

async function read(next: LayoutScope) {
  if (dirty.value && !(await canDiscard())) return
  scope.value = next
  const seq = ++sequence
  start.value = ''
  visible.value = true
  loading.value = true
  failed.value = false
  try {
    const { data } = await layoutApi.get(next)
    if (seq === sequence) reset(data)
  } catch {
    if (seq === sequence) failed.value = true
  } finally {
    if (seq === sequence) loading.value = false
  }
}

async function canDiscard() {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('当前修改尚未保存，继续会丢失这些修改。', '放弃修改？',
      { confirmButtonText: '放弃修改', cancelButtonText: '继续编辑' })
    return true
  } catch { return false }
}

async function close(done: () => void) {
  if (saving.value || !(await canDiscard())) return
  ++sequence
  start.value = ''
  done()
}

function compact(rule: LayoutRule): LayoutRule {
  const clean: LayoutRule = { target: rule.target, clause: rule.clause.trim() }
  if (rule.font?.trim()) clean.font = rule.font.trim()
  if (rule.western_font?.trim()) clean.western_font = rule.western_font.trim()
  if (rule.alignment) clean.alignment = rule.alignment
  if (rule.continuous) clean.continuous = true
  for (const key of numericFields) {
    const number = rule[key]
    if (typeof number === 'number' && Number.isFinite(number)) clean[key] = number
  }
  if (clean.spacing != null) clean.spacing_unit = rule.spacing_unit
  if (clean.indent != null) clean.indent_unit = rule.indent_unit
  if (clean.before != null) clean.before_unit = rule.before_unit
  if (clean.after != null) clean.after_unit = rule.after_unit
  return clean
}
function hasValue(rule: LayoutRule) { return Object.keys(compact(rule)).length > 2 }

async function save() {
  if (loading.value || saving.value || failed.value) return
  const rules = draft.value.rules.filter(hasValue).map(compact)
  const incomplete = rules.find(r => !r.clause || pairedFields.some(key => r[key] != null && !r[`${key}_unit`]))
  if (!draft.value.source.trim() || !draft.value.version.trim()) feedback.value = '请填写学校文件名称和版本。'
  else if (!rules.length) feedback.value = '请至少填写一项有正式依据的要求。'
  else if (incomplete) feedback.value = '请补全“' + layoutTargets[incomplete.target] + '”的条款位置和适用单位。'
  else {
    feedback.value = ''
    saving.value = true
    try {
      const { data } = await layoutApi.save(scope.value, { ...draft.value, rules })
      reset(data)
      ElMessage.success(layoutScopes[scope.value] + (data.active ? '排版规范已生效' : '排版规范已保存，暂未启用'))
    } catch {
      feedback.value = '未能保存。请核对录入内容，若其他人已修改，请重新读取。'
    } finally { saving.value = false }
  }
}
</script>

<template>
  <div class="layout-setting">
    <div><b>排版规范</b><p>按材料类型录入学校条款。未启用时只显示实测值。</p></div>
    <el-button @click="read(scope)">管理规范</el-button>
  </div>
  <el-drawer v-model="visible" title="学校排版规范" size="min(700px, 100vw)" append-to-body destroy-on-close :before-close="close">
    <div class="standard-editor">
      <label class="scope">适用材料
        <el-select :model-value="scope" aria-label="适用材料" :disabled="loading || saving" @change="read">
          <el-option v-for="(label, key) in layoutScopes" :key="key" :value="key" :label="label" />
        </el-select>
      </label>
      <el-skeleton v-if="loading" :rows="6" animated />
      <p v-else-if="failed" role="alert">规范未读取成功。<el-button link type="primary" @click="read(scope)">重试</el-button></p>
      <form v-else id="layout-standards-form" @submit.prevent="save">
        <fieldset :disabled="saving">
          <div class="fields source-fields">
            <label>学校文件名称<input v-model="draft.source" maxlength="96" required placeholder="正式文件全名" /></label>
            <label>版本或发布日期<input v-model="draft.version" maxlength="48" required /></label>
          </div>
          <p class="hint">仅填写文件中明确规定的项目。每组要求需标明对应页码或条款，未填写的项目不作判定。</p>
          <details v-for="rule in draft.rules" :key="scope + rule.target" :open="expanded.has(rule.target)">
            <summary>{{ layoutTargets[rule.target] }}<small>{{ hasValue(rule) ? '已填写' : '未设置' }}</small></summary>
            <div v-if="rule.target === 'page'" class="fields">
              <label v-for="(label, key) in margins" :key="key">{{ label }}（毫米）
                <input v-model.number="rule[key]" type="number" :min="key === 'width' || key === 'height' ? 0.01 : 0"
                       :max="key === 'width' || key === 'height' ? 2000 : 300" step="0.01" />
              </label>
            </div>
            <label v-else-if="rule.target === 'outline'" class="toggle">
              <input v-model="rule.continuous" type="checkbox" />标题从一级开始，向下不得跳级
            </label>
            <div v-else class="fields">
              <label>中文字体<input v-model="rule.font" maxlength="48" /></label>
              <label>西文字体<input v-model="rule.western_font" maxlength="48" /></label>
              <label>字号（磅）<input v-model.number="rule.size" type="number" min="0.01" max="300" step="0.01" /></label>
              <label>对齐方式
                <select v-model="rule.alignment" aria-label="对齐方式">
                  <option :value="undefined">不核对</option>
                  <option value="left">左对齐</option><option value="center">居中</option>
                  <option value="right">右对齐</option><option value="both">两端对齐</option>
                  <option value="distribute">分散对齐</option>
                </select>
              </label>
              <label>行距<input v-model.number="rule.spacing" type="number" min="0.01" max="300" step="0.01" /></label>
              <label>行距单位
                <select v-model="rule.spacing_unit" aria-label="行距单位">
                  <option :value="undefined">选择单位</option>
                  <option value="multiple">倍</option><option value="pt">固定值（磅）</option>
                  <option value="at_least">最小值（磅）</option>
                </select>
              </label>
              <template v-for="item in paragraphs" :key="item.key">
                <label>{{ item.label }}
                  <input v-model.number="rule[item.key]" type="number" min="0" max="300" step="0.01" />
                </label>
                <label>{{ item.label }}单位
                  <select v-model="rule[item.unit]" :aria-label="item.label + '单位'">
                    <option :value="undefined">选择单位</option>
                    <option :value="item.option">{{ item.name }}</option><option value="pt">磅</option>
                  </select>
                </label>
              </template>
            </div>
            <label class="clause">条款位置<input v-model="rule.clause" maxlength="96" placeholder="文件中的章节、条款或页码" /></label>
          </details>
        </fieldset>
      </form>
    </div>
    <template #footer>
      <p v-if="feedback" class="error" role="alert">{{ feedback }}</p>
      <div v-if="!loading && !failed" class="actions">
        <el-switch v-model="draft.active" :disabled="saving" :active-text="draft.active ? '已选择启用' : '暂不启用'" aria-label="启用排版规范" />
        <el-button :disabled="saving" @click="read(scope)">重新读取</el-button>
        <el-button type="primary" native-type="submit" form="layout-standards-form" :loading="saving" :disabled="!dirty">保存规范</el-button>
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
.layout-setting, .actions, .toggle, .scope { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.layout-setting { justify-content: space-between; padding-top: 16px; border-top: 1px solid var(--gx-border); }
.layout-setting div { flex: 1 1 190px; }
.layout-setting p, .hint, summary small { font-size: 13px; line-height: 1.6; margin: 5px 0 0; color: var(--gx-text-sub); }
.layout-setting b { font-weight: 550; }
.scope { margin: 0 0 18px; }
.scope .el-select { max-width: 210px; }
.standard-editor { font-size: 14px; color: var(--gx-text-main); }
fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
.fields { display: grid; gap: 12px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.fields label { min-width: 0; }
.fields input, .fields select, .clause input {
  box-sizing: border-box; display: block; font: inherit; color: inherit; background: var(--gx-surface);
  width: 100%; height: 36px; border-radius: 7px; border: 1px solid var(--gx-border); padding: 0 10px; margin-top: 6px;
}
input:focus-visible, select:focus-visible, summary:focus-visible { outline: 2px solid var(--gx-primary); outline-offset: 2px; }
.source-fields { grid-template-columns: 1.75fr 1fr; }
.hint { margin: 12px 0 18px; }
details { border-top: 1px solid var(--gx-border); }
summary { padding: 14px 0; font-weight: 600; cursor: pointer; }
summary small { float: right; margin: 0; font-weight: 400; }
.clause { display: block; margin: 12px 0 20px; }
.actions .el-switch { margin-right: auto; }
.actions .el-button { margin-left: 0; }
.error { text-align: left; margin: 0 0 8px; color: var(--gx-danger); }
@media (max-width: 500px) {
  .source-fields { grid-template-columns: minmax(0, 1fr); }
  .actions .el-switch { width: 100%; }
}
</style>
