<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { Check, Close, Document, Microphone, Monitor, VideoCamera, VideoPlay, View } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { aiApi } from '@/api/common'
import { createObservationRecorder, syncObservations, type ObservationSignal } from '@/api/practiceObservations'
import PracticeMedia from '@/components/PracticeMedia.vue'
import SectionContent from '@/components/SectionContent.vue'
import { formatDateTime } from '@/utils/datetime'
import { useUserStore } from '@/stores/user'
import type { PracticeSession, PracticeSpeechCapabilities, PracticeTurn } from '@/types/api'
import { speakLocally, primePracticeVoice, releasePracticeVoice } from '@/utils/practiceVoice'
import { usePageSection } from '@/utils/usePageSection'
import { usePracticeMaterials } from '@/utils/usePracticeMaterials'

const router = useRouter()
const route = useRoute()
const user = useUserStore()
const history = usePageSection<PracticeSession[]>(async () => (await aiApi.sessions()).data)
// 练习开始前的装饰波形，未访问任何设备。
const coverBars = [4, 6, 12, 18, 17, 20, 41, 54, 49, 28, 42, 54, 49, 30, 14, 19, 15, 9, 4, 4, 9, 16, 19, 13, 32, 50, 53, 39, 32, 51, 54, 39, 18, 19, 18, 12, 6, 4, 6, 13, 18, 16, 22, 43, 54, 47, 25, 44, 55]
const deviceError = ref('')
const observe = ref(false)
const showQuestion = ref(false)
const elapsed = ref(0)
let timer: ReturnType<typeof setInterval> | undefined
let resumedAt: number | null = null
let spent = 0

function startClock() {
  resumedAt = performance.now()
  timer = setInterval(() => {
    if (resumedAt != null) elapsed.value = Math.floor((spent + performance.now() - resumedAt) / 1000)
  }, 1000)
}

function stopClock() {
  clearInterval(timer)
  if (resumedAt != null) spent += performance.now() - resumedAt
  resumedAt = null
}

const dialog = ref<HTMLDialogElement | null>(null)
const room = ref(false)
const { ready, pending, failed, status: materialStatus, problem, load: loadMaterials } =
  usePracticeMaterials('lobby', () => room.value)
const paused = ref(false)
const finished = ref(false)
const stream = shallowRef<MediaStream | null>(null)
const sessionId = ref<number | null>(null)
const turn = shallowRef<PracticeTurn | null>(null)
const busy = ref(false)
const parentError = ref('')
const completionAudio = shallowRef<AbortController | null>(null)
let pendingAnswer = ''
let live = false
let requestId: string | null = null
let capabilities: Promise<PracticeSpeechCapabilities> | null = null
let audibleStart: { name: string; start: number } | null = null
let roomRequests: AbortController | null = null
let generation = 0
let deviceRequest = 0
let mounted = true
let observationRecorder: ReturnType<typeof createObservationRecorder> | null = null
const requestedId = computed(() => {
  const id = Number(route.query.session)
  return Number.isSafeInteger(id) && id > 0 ? id : null
})
const requestedSession = computed(() => history.data?.find(s => s.id === requestedId.value))
const unavailable = computed(() => history.status === 'ready' && route.query.session !== undefined && !requestedSession.value)

function recordObservation(signal: ObservationSignal) {
  if (!sessionId.value || !user.user?.id || !observe.value) return
  observationRecorder ??= createObservationRecorder(user.user.id, sessionId.value)
  void observationRecorder(signal)
}

function stopDevices() {
  stopClock()
  deviceRequest++
  stream.value?.getTracks().forEach(track => { track.onended = null; track.stop() })
  stream.value = null
}

function closeMedia() {
  audibleStart = null
  stopDevices()
  completionAudio.value?.abort()
  completionAudio.value = null
  releasePracticeVoice()
}

function pauseRoom() {
  if (!room.value || finished.value || paused.value) return
  paused.value = true
  closeMedia()
}

function visibilityChanged() { if (document.hidden) pauseRoom() }

async function leaveRoom() {
  roomRequests?.abort()
  roomRequests = null
  generation++
  closeMedia()
  dialog.value?.close()
  room.value = paused.value = finished.value = busy.value = false
  parentError.value = pendingAnswer = ''
  capabilities = null
  requestId = null
  turn.value = null
  sessionId.value = null
  observationRecorder = null
  if (mounted) {
    if (route.query.session !== undefined) await router.replace({ query: {} })
    await history.load()
  }
}

function openReport(id: number) {
  return router.push({ path: '/student/ai-report', query: { session: String(id) } })
}

function complete() {
  audibleStart = null
  finished.value = true
  stopDevices()
  if (sessionId.value && user.user?.id) void syncObservations(user.user.id, sessionId.value)
  if (document.hidden) return
  const sound = new AbortController()
  completionAudio.value = sound
  void speakLocally('本场模拟答辩已结束，谢谢你的回答。', sound.signal).catch(() => {})
}

// Always ask the server for the current unanswered turn. Retrying an acknowledged
// answer or a lost "next" response therefore resumes the same session.
async function advance() {
  const signal = roomRequests?.signal
  if (!signal || signal.aborted || busy.value || !room.value || paused.value || finished.value || !stream.value) return
  const run = generation
  const currentRun = () => mounted && room.value && run === generation
  busy.value = true
  parentError.value = ''
  try {
    if (sessionId.value === null) {
      requestId ??= crypto.randomUUID()
      const { data } = await aiApi.startLive(requestId, 8, signal)
      if (!currentRun()) return
      sessionId.value = data.session_id
      live = true
      if (data.finished) complete()
      else turn.value = data
      void router.replace({ query: { session: String(data.session_id) } }).catch(() => {})
      return
    }
    const id = sessionId.value
    if (!id || !currentRun()) return
    if (!turn.value) {
      const { data } = await aiApi.sessionDetail(id, signal)
      if (!currentRun()) return
      if (data.status === 'FINISHED') { complete(); return }
      live = data.live === true
      if (data.status === 'CREATED') {
        const started = await aiApi.startSession(id, signal)
        if (currentRun()) turn.value = started.data
        return
      }
    }
    if (pendingAnswer && turn.value) {
      if (live) {
        const { data } = await aiApi.advanceLive(id, { turn_no: turn.value.turn_no, answer: pendingAnswer }, signal)
        if (!currentRun()) return
        pendingAnswer = ''
        if (data.finished) complete()
        else turn.value = data
        return
      }
      await aiApi.answer(id, { question: turn.value.question, answer: pendingAnswer }, signal)
      if (!currentRun()) return
      pendingAnswer = ''
    }
    const { data } = await aiApi.next(id, signal)
    if (!currentRun()) return
    if (data.finished) complete()
    else turn.value = data
  } catch (e) {
    if (currentRun()) {
      const error = e as { response?: { data?: { message?: string } }; message?: string }
      parentError.value = error.response?.data?.message || '答辩服务暂未响应，请重试。'
    }
  } finally { if (currentRun()) busy.value = false }
}

function submitSpeech(text: string, endpointedAt: number) {
  if (!turn.value || busy.value || pendingAnswer || paused.value || finished.value || !text.trim()) return
  pendingAnswer = text.trim().slice(0, 8000)
  audibleStart = { name: 'practice:endpoint-to-question-audio-start', start: endpointedAt }
  void advance()
}

function preloadCapabilities(signal: AbortSignal) {
  if (!capabilities) {
    const pending = aiApi.speechCapabilities(signal).then(({ data }) => data)
    capabilities = pending
    // Permission prompts can outlast an HTTP failure. Observe it immediately and
    // retry on the first real turn, without blocking the camera preview.
    const reset = () => { if (capabilities === pending) capabilities = null }
    void pending.then(caps => { if (!caps.transcription) reset() }, reset)
  }
  return capabilities
}

function getCapabilities(): Promise<PracticeSpeechCapabilities> {
  return roomRequests ? preloadCapabilities(roomRequests.signal) : Promise.reject(new Error('练习已退出'))
}

function questionAudioStarted() {
  const sample = audibleStart
  audibleStart = null
  // Measure actual player start, not HTTP completion. Endpoint marks are emitted
  // after the recorder's silence detection; they do not represent last voiced PCM.
  if (sample && !paused.value) {
    try { performance.measure(sample.name, { start: sample.start, end: performance.now() }) }
    catch { /* Timing must never interrupt playback on browsers with older User Timing APIs. */ }
  }
}

async function acquire() {
  const attempt = ++deviceRequest
  primePracticeVoice()
  paused.value = false
  try {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('请使用支持摄像头和麦克风的浏览器，通过 HTTPS 或本机地址进入。')
    const devices = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    })
    if (!mounted || !room.value || attempt !== deviceRequest || document.hidden) {
      devices.getTracks().forEach(track => track.stop())
      return
    }
    if (!devices.getVideoTracks().some(t => t.readyState === 'live') || !devices.getAudioTracks().some(t => t.readyState === 'live')) {
      devices.getTracks().forEach(track => track.stop())
      throw new Error('摄像头或麦克风不可用。请连接设备后重新进入。')
    }
    if (!turn.value && !pendingAnswer)
      audibleStart = { name: 'practice:devices-ready-to-question-audio-start', start: performance.now() }
    startClock()
    stream.value = devices
    devices.getTracks().forEach(track => { track.onended = pauseRoom })
    if (!turn.value || pendingAnswer || parentError.value) await advance()
  } catch (e) {
    if (attempt !== deviceRequest || !mounted) return
    const error = e as Error
    deviceError.value = error.name === 'NotAllowedError' ? '进入视频答辩需要摄像头和麦克风权限。请允许两项权限后重试。'
      : error.name === 'NotFoundError' ? '未找到摄像头或麦克风。请连接两种设备后重试。'
      : error.name === 'NotReadableError' ? '设备被其他应用占用或暂不可用，请检查后重试。'
      : error.message || '音视频设备未能启动，请重试。'
    await leaveRoom()
  }
}

function enter(id: number | null = null) {
  if (room.value) return
  spent = elapsed.value = 0
  sessionId.value = id
  turn.value = null
  pendingAnswer = parentError.value = deviceError.value = ''
  roomRequests = new AbortController()
  live = false
  requestId = null
  void preloadCapabilities(roomRequests.signal)
  room.value = true
  generation++
  void nextTick(() => { if (room.value && !dialog.value?.open) dialog.value?.showModal() })
  void acquire()
}

onMounted(() => {
  document.addEventListener('visibilitychange', visibilityChanged)
  window.addEventListener('pagehide', pauseRoom)
})
onBeforeUnmount(() => {
  mounted = false
  roomRequests?.abort()
  generation++
  closeMedia()
  document.removeEventListener('visibilitychange', visibilityChanged)
  window.removeEventListener('pagehide', pauseRoom)
})
</script>

<template>
  <header class="workspace-heading has-actions">
    <div>
      <h1>模拟答辩</h1>
      <p>围绕本期课题进行视频问答，练习结果仅供复习参考。</p>
    </div>
    <div class="workspace-actions">
      <el-button :icon="Document" @click="router.push('/student/ai-report')">查看练习报告</el-button>
    </div>
  </header>

  <div class="lobby">
    <div class="preparation">
      <section class="practice-cover">
        <div class="cover-wave" aria-hidden="true">
          <i v-for="(height, index) in coverBars" :key="index" :style="{ height: height + 'px' }"></i>
        </div>
        <h2>{{ requestedSession?.status === 'FINISHED' ? '本次练习已结束' : requestedSession ? '继续上次的模拟答辩' : '准备好回答第一道问题了吗？' }}</h2>
        <p>听完问题后直接回答，停顿 2 至 3 秒后自动转写。</p>
      </section>
      <section class="table-card ready-materials">
        <header>
          <h2>本次练习材料</h2>
          <el-button link type="primary" @click="router.push('/student/ai-knowledge')">管理材料</el-button>
        </header>
        <SectionContent :status="materialStatus" label="练习材料" :rows="2" @retry="loadMaterials">
          <p v-if="problem" role="status" class="lobby-error">
            材料状态更新失败，当前显示上次结果。
            <el-button link type="primary" @click="loadMaterials">重新读取</el-button>
          </p>
          <p v-if="ready.length" aria-live="polite" class="ready-count">已就绪 {{ ready.length }} 份</p>
          <article v-for="doc in ready" :key="doc.id" class="source">
            <el-icon><Document /></el-icon>
            <div>
              <h3>{{ doc.document_name }}</h3>
              <p>{{ doc.practice_upload ? '个人练习材料' : '本期课题材料' }} · {{ doc.chunk_count }} 个片段</p>
            </div>
          </article>
          <p v-if="pending" role="status" aria-live="polite" class="preparing">
            正在准备 {{ pending }} 份材料，就绪后自动更新。{{ ready.length ? '现在开始仅使用已就绪的材料。' : '' }}
          </p>
          <p v-if="failed" role="status" class="lobby-error">{{ failed }} 份材料未能完成索引，请在知识准备中查看原因。</p>
          <div v-if="!ready.length && !pending && !failed && !problem" class="no-material">
            <p>先上传报告草稿或项目源码，材料就绪后即可开始练习。</p>
            <el-button type="primary" plain @click="router.push('/student/ai-knowledge')">前往知识准备</el-button>
          </div>
        </SectionContent>
        <p v-if="deviceError || unavailable" role="alert" class="lobby-error">{{ deviceError || '这场练习不可用，请从本人的练习记录进入。' }}</p>
        <div class="lobby-actions">
          <span><el-icon><VideoCamera /></el-icon>相机与麦克风尚未开启</span>
          <el-button v-if="requestedSession?.status === 'FINISHED'" type="primary" @click="openReport(requestedSession.id)">查看练习报告</el-button>
          <el-button v-else-if="requestedSession" type="primary" @click="enter(requestedSession.id)">继续视频答辩</el-button>
          <el-button v-else-if="route.query.session === undefined" type="primary" :icon="VideoPlay"
            :disabled="materialStatus !== 'ready' || problem || !ready.length" @click="enter()">开始视频答辩</el-button>
          <el-button v-else-if="unavailable" type="primary" @click="router.replace({ query: {} })">返回练习列表</el-button>
        </div>
      </section>
    </div>

    <aside>
      <section class="table-card settings">
        <h2>设备与隐私</h2>
        <article>
          <el-icon><Monitor /></el-icon>
          <div><h3>本机预览</h3><p>镜头画面只在本机显示。</p></div>
        </article>
        <article>
          <el-icon><Microphone /></el-icon>
          <div><h3>录音与转写</h3><p>录音发送至转写服务，转写文字与材料用于模型评阅。</p></div>
        </article>
        <article>
          <el-icon><View /></el-icon>
          <div>
            <h3>环境提醒 · {{ observe ? '已开启' : '已关闭' }}</h3>
            <p>在本机检测镜头人数，将人数异常和切页提醒记录在练习报告中。</p>
          </div>
          <el-switch v-model="observe" aria-label="在练习报告中记录镜头人数和切页提醒" />
        </article>
        <article>
          <el-icon><Document /></el-icon>
          <div>
            <h3>题目字幕</h3>
            <p>默认只听语音。开启后同时显示当前提问，仍需口头作答。</p>
          </div>
          <el-switch v-model="showQuestion" aria-label="显示题目字幕" />
        </article>
      </section>
      <section class="table-card history">
        <header>
          <h2>历史练习</h2>
          <el-button link type="primary" @click="router.push('/student/ai-report')">全部报告</el-button>
        </header>
        <SectionContent :status="history.status" label="练习记录" :rows="2" @retry="history.load">
          <p v-if="!history.data?.length" class="no-history">暂无练习记录</p>
          <button v-for="s in history.data" :key="s.id" type="button" class="session-row"
            @click="s.status === 'FINISHED' ? openReport(s.id) : enter(s.id)">
            <b v-if="s.overall_score != null">{{ s.overall_score }}</b>
            <el-icon v-else><Document v-if="s.status === 'FINISHED'" /><VideoPlay v-else /></el-icon>
            <span>
              <strong>练习 #{{ s.id }}</strong>
              <small v-if="s.status === 'FINISHED' && s.finished_at">{{ formatDateTime(s.finished_at) }}</small>
              <small v-else>已回答 {{ s.answered_count }} / {{ s.question_count }} 题</small>
            </span>
            <span>{{ s.status === 'FINISHED' ? '查看报告' : '继续练习' }}</span>
          </button>
        </SectionContent>
      </section>
    </aside>
  </div>

  <Teleport to="body">
    <dialog v-if="room" ref="dialog" class="oral-room" aria-label="视频模拟答辩" @cancel.prevent="leaveRoom">
      <section v-if="finished" class="room-overlay" aria-label="答辩已结束">
        <el-icon class="complete-icon"><Check /></el-icon>
        <h2>本次练习已结束</h2>
        <p>摄像头和麦克风已关闭。可前往报告查看评阅进度。</p>
        <div class="room-buttons">
          <button class="room-button" aria-label="查看练习报告" @click="sessionId && openReport(sessionId)"><el-icon><Document /></el-icon>查看练习报告</button>
          <button class="room-button leave" aria-label="退出视频答辩" @click="leaveRoom"><el-icon><Close /></el-icon>退出练习</button>
        </div>
      </section>
      <PracticeMedia v-else-if="stream && !paused" :stream="stream" :session-id="sessionId" :turn-no="turn?.turn_no ?? null"
                     :follow-up="turn?.is_follow_up" :elapsed="elapsed" :show-question="showQuestion" @pause="pauseRoom"
                     :question="turn?.question || ''" :active="!!turn && !busy && !parentError" :parent-error="parentError"
                     :observe="observe" :get-capabilities="getCapabilities" @audio-start="questionAudioStarted"
                     @answer="submitSpeech" @retry="advance" @leave="leaveRoom" @signal="recordObservation" />
      <section v-else class="room-overlay" :aria-label="paused ? '已暂停答辩' : '等待摄像头和麦克风授权'">
        <el-icon class="device-icon"><Microphone /></el-icon>
        <h2>{{ paused ? '练习已暂停' : '正在等待设备授权' }}</h2>
        <p>{{ paused ? '摄像头和麦克风已关闭，未提交的回答需重新录制。' : '请在浏览器中允许访问摄像头和麦克风。' }}</p>
        <div class="room-buttons">
          <button v-if="paused" class="room-button" aria-label="恢复视频答辩" @click="acquire"><el-icon><VideoPlay /></el-icon>恢复练习</button>
          <button class="room-button leave" aria-label="退出视频答辩" @click="leaveRoom"><el-icon><Close /></el-icon>退出练习</button>
        </div>
      </section>
    </dialog>
  </Teleport>
</template>

<style scoped>
:global(body:has(dialog.oral-room[open]) #app) { visibility: hidden; }
.lobby { display: grid; grid-template-columns: minmax(0, 1fr) minmax(306px, 33%); align-items: start; gap: 20px; }
.preparation, .lobby aside { display: grid; gap: 20px; min-width: 0; }
.lobby section { margin: 0; min-width: 0; }
.lobby h2, .lobby h3, .lobby p { margin: 0; line-height: 1.65; }
.lobby h2 { font-size: 18px; font-weight: 600; }
.lobby h3 { font-size: 15px; font-weight: 550; overflow-wrap: anywhere; }
.lobby p, .lobby small { color: var(--gx-text-sub); font-size: 13px; }
.practice-cover {
  min-height: 210px; padding: 20px; text-align: center; background: var(--gx-navy); color: white;
  display: grid; grid-template-columns: minmax(0, 1fr); place-items: center; align-content: center; gap: 10px; border-radius: 16px;
}
.cover-wave { display: flex; align-items: center; justify-content: center; gap: min(0.7vw, 4px); width: min(100%, 420px); height: 68px; }
.cover-wave i { min-width: 0; width: 4px; background: var(--gx-apricot); border-radius: 2px; }
.cover-wave i:nth-child(n+37) { background: var(--gx-text-muted); }
.practice-cover h2 { font: 600 24px/1.5 var(--gx-serif); }
.practice-cover p { color: var(--gx-cloud); font-size: 14px; }
.lobby header, .lobby-actions, .lobby-actions span, .lobby article, .session-row { display: flex; align-items: center; gap: 12px; }
.lobby header, .lobby-actions { justify-content: space-between; flex-wrap: wrap; }
.lobby .ready-count { color: var(--gx-success); margin-top: 8px; }
.lobby article { padding: 16px 0; }
.lobby article > div { flex: 1; min-width: 0; }
.lobby article > .el-icon, .session-row b, .session-row > .el-icon {
  color: var(--gx-link); font-size: 20px; width: 40px; height: 40px; border-radius: 11px;
  background: var(--gx-wash); display: grid; place-items: center; flex: none;
}
.session-row b { font-size: 17px; font-weight: 600; }
.lobby .source + .source, .session-row + .session-row { border-top: 1px solid var(--gx-border); }
.lobby .preparing, .lobby .lobby-error, .no-material { padding: 12px 16px; border-radius: 10px; margin-top: 12px; }
.no-material { display: grid; gap: 16px; padding-block: 32px; justify-items: center; background: var(--gx-surface-subtle); }
.lobby .preparing { color: var(--gx-link); background: var(--gx-wash); }
.lobby .lobby-error { color: var(--gx-danger); background: var(--gx-danger-bg); }
.lobby-actions { margin-top: 16px; padding-top: 18px; border-top: 1px solid var(--gx-border); }
.lobby-actions span { color: var(--gx-text-sub); font-size: 13px; }
.lobby-actions .el-icon { font-size: 18px; }
.lobby-actions .el-button { height: 48px; font-size: 15px; padding: 0 24px; }
.lobby .settings article { align-items: flex-start; padding-bottom: 0; }
.lobby .settings .el-icon { width: 32px; height: 32px; font-size: 17px; }
.history header { margin-bottom: 8px; }
.history .no-history { margin-top: 18px; }
.session-row {
  padding: 14px 0; border: 0; font: inherit; font-size: 13px; width: 100%; text-align: left; background: none;
  cursor: pointer; color: var(--gx-link); overflow-wrap: anywhere;
}
.session-row strong { font-size: 14px; color: var(--gx-text-main); font-weight: 550; }
.session-row small { display: block; margin-top: 5px; font-size: 12px; }
.session-row span:last-child { margin-left: auto; flex: none; }
.session-row:hover strong { color: var(--gx-link); }
@media (max-width: 1090px) {
  .lobby { grid-template-columns: minmax(0, 1fr); }
  .lobby aside { grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; }
}
@media (max-width: 700px) {
  .lobby, .preparation, .lobby aside { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .lobby h2 { font-size: 16px; }
  .practice-cover { min-height: 178px; padding: 14px; gap: 6px; }
  .practice-cover h2 { font-size: 19px; }
  .practice-cover p { font-size: 13px; }
  .lobby-actions .el-button { width: 100%; }
}
.oral-room { position: fixed; inset: 0; width: 100%; max-width: none; height: 100dvh; max-height: none; margin: 0; padding: 0; border: 0; background: var(--gx-night); color: white; overflow: hidden; }
.oral-room::backdrop { background: var(--gx-night); }
.room-overlay { height: 100%; display: grid; align-content: center; justify-items: center; gap: 18px; padding: 18px; text-align: center; }
.room-overlay h2, .room-overlay p { margin: 0; }
.room-overlay p { color: var(--gx-cloud); font-size: 14px; }
.room-buttons { display: flex; gap: 12px; flex-wrap: wrap; justify-content: center; }
.room-button { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; background: white; color: var(--gx-navy); border: 0; border-radius: 10px; height: 46px; font-size: 14px; padding: 0 14px; }
.room-button.leave { background: var(--gx-slate); color: white; }
.room-button:focus-visible { outline: 3px solid white; outline-offset: 4px; }
.complete-icon, .device-icon { color: var(--gx-mint); font-size: 44px; }
</style>
