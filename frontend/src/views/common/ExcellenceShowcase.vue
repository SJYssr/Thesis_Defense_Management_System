<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { excellenceApi } from '@/api/defense'
import { academicYearApi } from '@/api/common'
import { useUserStore } from '@/stores/user'
import { aiEnabled } from '@/stores/app'
import { streamWorkflowAssist } from '@/utils/aiWorkflow'
import { downloadBlob } from '@/utils/download'

const digestMap = reactive<Record<number, { loading: boolean; data: any }>>({})
async function loadDigest(item: any) {
  if (!item?.id) return
  if (digestMap[item.id]?.loading) return
  digestMap[item.id] = { loading: true, data: null }
  try {
    const res = await streamWorkflowAssist('showcase_digest', { nomination_id: item.id }, {
      onError: (m) => ElMessage.warning(m),
    })
    digestMap[item.id] = { loading: false, data: res }
  } catch (e: any) {
    digestMap[item.id] = { loading: false, data: null }
    ElMessage.warning(e?.message || 'AI 亮点速览暂不可用')
  }
}

const draftingReason = ref(false)
async function draftNominationReason() {
  if (!nomForm.cycle_id || draftingReason.value) return
  draftingReason.value = true
  try {
    const res = await streamWorkflowAssist('excellence_reason', { cycle_id: nomForm.cycle_id }, {
      onError: (m) => ElMessage.warning(m),
    })
    if (res?.nomination_reason) {
      nomForm.nomination_reason = res.nomination_reason
      ElMessage.success('已生成规范推优推荐理由')
    }
  } catch (e: any) {
    ElMessage.warning(e?.message || 'AI 起草推荐理由暂不可用')
  } finally {
    draftingReason.value = false
  }
}

const userStore = useUserStore()
const canNominate = computed(() => userStore.role === 'TEACHER' || userStore.role === 'ADMIN')

const loading = ref(false)
const items = ref<any[]>([])
const years = ref<string[]>([])
const query = reactive({ academic_year: '', award_level: '', keyword: '' })

async function load() {
  loading.value = true
  try {
    const res = await excellenceApi.showcase({
      academic_year: query.academic_year || undefined,
      award_level: query.award_level || undefined,
      keyword: query.keyword.trim() || undefined,
    })
    items.value = res.data || []
  } catch { /* 已提示 */ }
  finally { loading.value = false }
}

async function downloadFile(item: any) {
  try {
    const res: any = await excellenceApi.downloadShowcaseFile(item.id)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), item.public_file_name || `${item.archive_title || '优秀论文'}.pdf`)
  } catch { /* 已提示 */ }
}

// 教师/管理员快速推荐入口
const eligibleDrawer = ref(false)
const eligibleLoading = ref(false)
const eligibleList = ref<any[]>([])
const thresholds = ref({ min_score: 90, max_plagiarism: 15 })
const nomDialog = ref(false)
const nomSubmitting = ref(false)
const nomForm = reactive({ cycle_id: 0, student_name: '', topic_title: '', award_level: 'COLLEGE', nomination_reason: '' })

async function openEligibleDrawer() {
  eligibleDrawer.value = true
  eligibleLoading.value = true
  try {
    const res = await excellenceApi.eligible(query.academic_year || undefined)
    eligibleList.value = res.data?.items || []
    if (res.data?.thresholds) thresholds.value = res.data.thresholds
  } catch { /* 已提示 */ }
  finally { eligibleLoading.value = false }
}

function openNominate(row: any) {
  nomForm.cycle_id = row.cycle_id
  nomForm.student_name = row.student_name
  nomForm.topic_title = row.topic_title
  nomForm.award_level = 'COLLEGE'
  nomForm.nomination_reason = ''
  nomDialog.value = true
}

async function submitNomination() {
  if (nomForm.nomination_reason.trim().length < 5) {
    ElMessage.warning('请填写不少于 5 个字的推荐理由')
    return
  }
  nomSubmitting.value = true
  try {
    await excellenceApi.nominate({
      cycle_id: nomForm.cycle_id,
      award_level: nomForm.award_level,
      nomination_reason: nomForm.nomination_reason.trim(),
    })
    ElMessage.success('已提交优秀论文推优提名，等待教务评审')
    nomDialog.value = false
    await openEligibleDrawer()
  } catch { /* 已提示 */ }
  finally { nomSubmitting.value = false }
}

onMounted(async () => {
  try {
    const { data } = await academicYearApi.list()
    years.value = data.years || []
  } catch { /* 静默 */ }
  await load()
})
</script>

<template>
  <div class="page-wrap">
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs"><div class="tab active">全校优秀毕业论文（设计）展馆</div></div>
        <div class="tab-actions">
          <el-button v-if="canNominate" type="primary" @click="openEligibleDrawer">推优推荐（我的达标学生）</el-button>
        </div>
      </div>

      <div class="filter-bar">
        <el-select v-model="query.academic_year" placeholder="全部学年" clearable style="width: 140px" @change="load">
          <el-option v-for="y in years" :key="y" :label="y" :value="y" />
        </el-select>
        <el-select v-model="query.award_level" placeholder="全部奖项" clearable style="width: 140px" @change="load">
          <el-option label="校级优秀" value="UNIVERSITY" />
          <el-option label="院级优秀" value="COLLEGE" />
        </el-select>
        <el-input v-model="query.keyword" clearable placeholder="搜索课题名称 / 作者 / 导师 / 关键词" style="width: 280px" @keyup.enter="load" @clear="load" />
        <el-button type="primary" @click="load">检索</el-button>
      </div>

      <div v-loading="loading">
        <el-empty v-if="!items.length" description="暂未收录符合条件的优秀毕业论文（设计）作品" />
        <div v-else class="showcase-grid">
          <article v-for="item in items" :key="item.id" class="showcase-card">
            <div class="card-top">
              <div class="badges">
                <el-tag :type="item.award_level === 'UNIVERSITY' ? 'danger' : 'warning'" effect="dark" size="small">
                  {{ item.award_level_cn }}
                </el-tag>
                <el-tag type="info" effect="plain" size="small">{{ item.academic_year }}</el-tag>
              </div>
              <span class="score-pill">{{ item.final_score }} 分</span>
            </div>

            <h3 class="work-title">{{ item.archive_title || item.topic_title }}</h3>

            <div class="meta-line">
              <span>作者：<b>{{ item.student_name }}</b>（{{ item.college_name }} · {{ item.major_name }}）</span>
              <span>指导教师：<b>{{ item.teacher_name }}</b></span>
            </div>

            <div v-if="item.keywords" class="kw-row">关键词：{{ item.keywords }}</div>

            <p v-if="item.abstract" class="abstract">{{ item.abstract }}</p>
            <div class="reason-box">
              <span class="reason-label">评审推荐理由：</span>{{ item.nomination_reason }}
            </div>

            <div v-if="digestMap[item.id]?.data" class="digest-box">
              <div class="digest-one">{{ digestMap[item.id].data.one_liner }}</div>
              <ul v-if="digestMap[item.id].data.highlights?.length">
                <li v-for="(h, hi) in digestMap[item.id].data.highlights" :key="hi">{{ h }}</li>
              </ul>
            </div>

            <div class="card-foot">
              <el-button v-if="aiEnabled" size="small" link type="primary" :loading="digestMap[item.id]?.loading" @click="loadDigest(item)">
                {{ digestMap[item.id]?.data ? '刷新 AI 亮点速览' : 'AI 一句话读懂亮点' }}
              </el-button>
              <el-button v-if="item.full_text_allowed" type="primary" size="small" plain @click="downloadFile(item)">
                下载公开全文（{{ item.public_file_name }}）
              </el-button>
              <span v-else class="muted">作者未授权公开全文，仅展示题录与获奖简介</span>
            </div>
          </article>
        </div>
      </div>
    </div>

    <el-drawer v-model="eligibleDrawer" size="min(760px, 100vw)" title="推优候选名单（达标学生）">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        :title="`当前推优门槛：终期正式答辩成绩 ≥ ${thresholds.min_score} 分，查重率 ≤ ${thresholds.max_plagiarism}%。`"
      />
      <div v-loading="eligibleLoading">
        <el-empty v-if="!eligibleList.length" description="暂无已发布终期成绩达标的候选学生" />
        <el-table v-else :data="eligibleList" size="small">
          <el-table-column label="学生" width="120">
            <template #default="{ row }">
              <strong>{{ row.student_name }}</strong>
              <div class="muted">{{ row.student_no }}</div>
            </template>
          </el-table-column>
          <el-table-column prop="topic_title" label="课题" min-width="180" />
          <el-table-column prop="final_score" label="终期分" width="75" align="center" />
          <el-table-column label="查重率" width="85" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.plagiarism_rate != null" size="small" :type="row.plagiarism_ok ? 'success' : 'danger'" effect="plain">
                {{ row.plagiarism_rate }}%
              </el-tag>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="105" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.nomination_status" size="small" :type="row.nomination_status === 'APPROVED' ? 'success' : row.nomination_status === 'REJECTED' ? 'danger' : 'warning'">
                {{ row.nomination_status_cn }}
              </el-tag>
              <span v-else class="muted">未提名</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button
                v-if="!row.nomination_status || row.nomination_status === 'REJECTED'"
                size="small"
                type="primary"
                text
                :disabled="!row.plagiarism_ok"
                @click="openNominate(row)"
              >提名推优</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-drawer>

    <el-dialog v-model="nomDialog" title="提名优秀毕业论文（设计）" width="500px">
      <el-form label-width="85px">
        <el-form-item label="学生">{{ nomForm.student_name }}</el-form-item>
        <el-form-item label="课题">{{ nomForm.topic_title }}</el-form-item>
        <el-form-item label="推荐级别">
          <el-radio-group v-model="nomForm.award_level">
            <el-radio value="COLLEGE">院级优秀</el-radio>
            <el-radio value="UNIVERSITY">校级优秀</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="推荐理由">
          <div v-if="aiEnabled" style="width:100%;display:flex;justify-content:flex-end;margin-bottom:4px">
            <el-button link type="primary" size="small" :loading="draftingReason" @click="draftNominationReason">AI 起草规范推荐理由</el-button>
          </div>
          <el-input v-model="nomForm.nomination_reason" type="textarea" :rows="4" maxlength="2000" show-word-limit placeholder="说明论文选题价值、学术规范、创新点或工程应用成果" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="nomDialog = false">取消</el-button>
        <el-button type="primary" :loading="nomSubmitting" @click="submitNomination">提交提名</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-bar { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
.showcase-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 16px; }
.showcase-card {
  border: 1px solid #e6e6e1; border-radius: 12px; padding: 18px 20px; background: #fff;
  display: flex; flex-direction: column; gap: 10px;
}
.card-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.badges { display: flex; gap: 6px; align-items: center; }
.score-pill { font-size: 16px; font-weight: 700; color: #1b5e4a; }
.work-title { margin: 0; font-size: 16px; line-height: 1.45; color: #18181b; }
.meta-line { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 12.5px; color: #52525b; }
.kw-row { font-size: 12px; color: #71717a; }
.abstract { margin: 0; font-size: 13px; line-height: 1.65; color: #3f3f46; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.reason-box { background: #f8f8f5; border-radius: 8px; padding: 10px 12px; font-size: 12.5px; color: #52525b; line-height: 1.55; }
.reason-label { font-weight: 600; color: #27272a; }
.card-foot { margin-top: auto; padding-top: 6px; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.digest-box { background: #f4faf7; border: 1px solid #d7e5de; border-radius: 8px; padding: 10px 12px; font-size: 12.5px; color: #27272a; }
.digest-one { font-weight: 600; color: #1b5e4a; margin-bottom: 4px; }
.digest-box ul { margin: 0; padding-left: 16px; line-height: 1.55; color: #3f3f46; }
.muted { color: #909399; font-size: 12px; }
</style>
