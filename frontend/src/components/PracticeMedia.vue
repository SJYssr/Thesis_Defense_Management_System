<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Loading, Microphone, RefreshRight, Warning, Headset, VideoPause, VideoCamera, SwitchButton } from '@element-plus/icons-vue'
import { systemName } from '@/stores/app'
import { useUserStore } from '@/stores/user'
import request from '@/api/request'
import type { ApiEnvelope, PracticeSpeechCapabilities } from '@/types/api'
import type { ObservationSignal } from '@/api/practiceObservations'
import PracticeObservation from './PracticeObservation.vue'
import { activeContext, localMandarinVoice, primePracticeVoice, speakLocally, speakWithServer } from '@/utils/practiceVoice'
import { prepareAnswerRecorder, recordAnswer } from '@/utils/practiceRecorder'

const props = defineProps<{
  followUp?: boolean; elapsed: number; showQuestion: boolean
  stream: MediaStream; sessionId: number | null; turnNo: number | null; question: string
  active: boolean; parentError?: string; observe?: boolean; getCapabilities: () => Promise<PracticeSpeechCapabilities>
}>()
const emit = defineEmits<{
  answer: [text: string, endpointedAt: number]; audioStart: []; retry: []; leave: []; pause: []; signal: [kind: ObservationSignal]
}>()
const user = useUserStore()
const video = ref<HTMLVideoElement | null>(null)
const videoReady = ref(false)
const videoFault = ref(false)
const stage = ref<'waiting' | 'speaking' | 'listening' | 'transcribing' | 'fault'>('waiting')
const parentGuidance = computed(() => {
  const error = props.parentError || ''
  if (!error) return ''
  if (/材料.{0,8}(不足|不够|已更新|已移除)|没有可核对|缺少可核对|补充材料/.test(error))
    return '当前材料无法支持这次练习。请退出答辩，检查或补充自己的材料后重新开始。'
  if (/繁忙|频繁|限流|超时/.test(error))
    return '答辩服务暂时繁忙，请稍候点击重试。'
  if (/未配置|未绑定|尚未绑定/.test(error))
    return '答辩服务还没有准备好，请联系管理员后重试。'
  return '答辩暂时中断，请点击重试，或退出后继续这场练习。'
})
const status = computed(() => {
  if (videoFault.value) return '视频预览中断，请重试'
  if (parentGuidance.value) return parentGuidance.value
  return { waiting: '请稍候', speaking: '老师正在提问', listening: '正在听你回答，讲完后停顿片刻', transcribing: '正在识别回答', fault: guidance.value || '语音中断，请重试' }[stage.value]
})
const fault = computed(() => !!props.parentError || videoFault.value || stage.value === 'fault')
const levels = ref<number[]>(Array(48).fill(0))
const voiced = ref(false)
const answerSeconds = ref(0)
const recordingLimit = ref(0)
const guidance = ref('')
let finishRecording: (() => void) | null = null

function duration(seconds: number) {
  const part = (n: number) => Math.floor(n).toString().padStart(2, '0')
  return part(seconds / 60) + ':' + part(seconds % 60)
}
function finishAnswer() {
  if (!voiced.value || fault.value || stage.value !== 'listening' || !finishRecording) return
  finishRecording()
  finishRecording = null
  stage.value = 'transcribing'
}

const retryIndex = ref(0)
const videoAttempt = ref(0)
let cachedSpeech: Blob | null = null
let retryServerAfter = 0
let retryAudio: Blob | null = null
let endpointedAt = 0
let key = ''
let delivered = false

watch([video, () => props.stream, videoAttempt], async ([el, stream], _, cleanup) => {
  videoReady.value = false
  videoFault.value = false
  if (!el) return
  let current = true
  el.srcObject = stream
  const failed = () => { videoReady.value = false; videoFault.value = true }
  el.addEventListener('error', failed)
  cleanup(() => {
    current = false
    el.removeEventListener('error', failed)
    el.srcObject = null
  })
  try { await el.play(); if (current) videoReady.value = true } catch { if (current) failed() }
}, { flush: 'post' })

async function ask(path: string, question: string, signal: AbortSignal, serverSpeech: boolean) {
  let reported = false
  const started = () => {
    stage.value = 'speaking'
    if (!reported) emit('audioStart')
    reported = true
  }
  // A downloaded enhanced Mandarin voice avoids the round trip without choosing a compact/system voice over neural TTS.
  // An unverified or cloud-backed system voice never receives student-specific questions.
  const serverReady = serverSpeech && performance.now() >= retryServerAfter
  if (!serverReady || localMandarinVoice(true)) {
    try { await speakLocally(question, signal, started, serverReady ? 'server' : 'offline'); return }
    catch (error) {
      signal.throwIfAborted()
      if (!serverReady || reported) throw error
    }
  }
  let candidate = cachedSpeech
  const voice = await speakWithServer(question, signal, async preparing => {
    const options = { responseType: 'blob' as const, _silent: true, signal: preparing, timeout: 60000 }
    try { candidate ??= await request.get<Blob, Blob>(path + '/speech', options) }
    catch (error) {
      preparing.throwIfAborted()
      const status = (error as { response?: { status?: number } }).response?.status
      // Respect a busy provider. One slow or cancelled request must not switch every following question to eSpeak.
      if (status === 429) retryServerAfter = performance.now() + 60000
      else if (status && status >= 500) retryServerAfter = performance.now() + 5000
      throw error
    }
    preparing.throwIfAborted()
    return candidate
  }, started)
  signal.throwIfAborted()
  if (voice === 'server') cachedSpeech = candidate
}

async function transcribe(path: string, wav: Blob, signal: AbortSignal) {
  const form = new FormData()
  form.append('file', wav, 'answer.wav')
  const options = { signal, _silent: true, _retryOralRateLimit: true, timeout: 120000 }
  try {
    const { data } = await request.post<unknown, ApiEnvelope<{ text: string }>>(path + '/transcription', form, options)
    return data.text.trim()
  } catch (error) {
    const status = (error as { response?: { status?: number } }).response?.status
    // An unintelligible recording needs a new attempt. Transport failures keep the original WAV.
    if (status === 422) return ''
    throw error
  }
}

async function conduct(sid: number, turn: number, question: string, stream: MediaStream, signal: AbortSignal) {
  const path = `/ai/defense/sessions/${sid}/turns/${turn}`
  const caps = await props.getCapabilities()
  signal.throwIfAborted()
  if (!caps.transcription) throw new Error('请在系统设置绑定语音转写服务')
  const maxSeconds = Math.max(1, Math.min(90, Math.floor(caps.max_recording_seconds || 90)))
  if (!retryAudio) {
    // Load the worklet while the teacher speaks. Connect the microphone only after playback ends.
    void activeContext(signal).then(prepareAnswerRecorder).catch(() => {})
    await ask(path, question, signal, caps.speech)
  }
  for (let attempt = 0; attempt < 3; attempt++) {
    signal.throwIfAborted()
    if (!retryAudio) {
      const context = await activeContext(signal)
      voiced.value = false
      answerSeconds.value = 0
      recordingLimit.value = maxSeconds
      levels.value = Array(48).fill(0)
      const wav = await recordAnswer(stream, context, maxSeconds, signal, finish => {
        finishRecording = finish
        stage.value = 'listening'
      }, reading => {
        if (stage.value !== 'listening') return
        voiced.value = reading.started
        answerSeconds.value = reading.started ? reading.seconds : 0
        const strength = Math.min(1, Math.sqrt(reading.rms * 5))
        levels.value = [...levels.value.slice(1), strength]
      })
      signal.throwIfAborted()
      finishRecording = null
      endpointedAt = performance.now()
      retryAudio = wav
    }
    if (retryAudio) {
      stage.value = 'transcribing'
      const text = await transcribe(path, retryAudio, signal)
      signal.throwIfAborted()
      retryAudio = null
      if (text) {
        delivered = true
        stage.value = 'waiting'
        emit('answer', text, endpointedAt)
        return
      }
    }
    if (attempt < 2) {
      stage.value = 'speaking'
      await speakLocally('刚才没有听清，请再说一遍。', signal)
    }
  }
  throw new Error('没有听清回答')
}

watch([() => props.sessionId, () => props.turnNo, () => props.question, () => props.active,
       () => props.parentError, () => props.stream, videoReady, retryIndex], async (
  [sid, turn, question, active, error, stream, ready], _, cleanup
) => {
  const turnKey = `${sid}-${turn}-${question}`
  if (turnKey !== key) {
    key = turnKey
    cachedSpeech = retryAudio = null
    delivered = false
  }
  stage.value = 'waiting'
  guidance.value = ''
  finishRecording = null
  if (!sid || !turn || !question || !active || error || !ready || delivered || document.hidden) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    await conduct(sid, turn, question, stream, controller.signal)
  } catch (error) {
    if (!controller.signal.aborted) {
      stage.value = 'fault'
      const spokenError = capsErrorMessage(error)
      guidance.value = spokenError
      void speakLocally(spokenError, controller.signal).catch(() => {})
    }
  }
}, { immediate: true })

function capsErrorMessage(error: unknown) {
  if (error instanceof Error && error.message.startsWith('请在系统设置'))
    return '语音转写还没有设置好，请联系管理员。'
  return '语音暂时中断，请点击重试。'
}

watch(parentGuidance, (message, _, cleanup) => {
  if (!message || document.hidden) return
  const prompt = new AbortController()
  cleanup(() => prompt.abort())
  void speakLocally(message, prompt.signal).catch(() => {})
}, { immediate: true })

function retry() {
  primePracticeVoice()
  if (videoFault.value) videoAttempt.value++
  else if (props.parentError) emit('retry')
  else retryIndex.value++
}

onBeforeUnmount(() => { retryAudio = cachedSpeech = null })
</script>

<template>
  <section class="oral-stage" aria-label="视频模拟答辩" :data-phase="fault ? 'fault' : stage">
    <header>
      <div class="room-name">
        <span class="logo"><img src="/art/brand.svg" alt="" /></span>
        <strong>{{ systemName }}</strong><span>模拟答辩</span>
      </div>
      <span class="clock" aria-label="练习时长">{{ duration(elapsed) }}</span>
      <button type="button" class="room-action leave" aria-label="离开答辩" @click="emit('leave')">
        <SwitchButton />退出练习
      </button>
    </header>

    <div class="live-grid">
      <div class="camera">
        <video ref="video" autoplay playsinline muted aria-label="本人摄像头画面" />
        <span class="preview"><VideoCamera />仅本机预览</span>
        <span class="name"><Microphone v-if="stage === 'listening' && !fault" />{{ user.user?.real_name }}</span>
      </div>

      <section class="prompt" :class="{ listening: stage === 'listening' && !fault }">
        <div class="prompt-head">
          <span class="spark"><img src="/art/spark.svg" alt="" /></span>
          <strong>答辩老师</strong>
          <span v-if="turnNo">{{ followUp ? '追问 · ' : '' }}第 {{ turnNo }} 轮</span>
        </div>
        <div class="voice-progress" aria-hidden="true">
          <i :class="{ active: stage !== 'waiting' }"></i>
          <i :class="{ active: stage === 'listening' || stage === 'transcribing' }"></i>
          <i :class="{ active: stage === 'transcribing' }"></i>
        </div>
        <h2 v-if="showQuestion && question && !fault && stage !== 'waiting'">{{ question }}</h2>
        <div class="room-status" :class="{ fault }" role="status" :aria-label="status">
          <Warning v-if="fault" />
          <Microphone v-else-if="stage === 'listening'" />
          <Headset v-else-if="stage === 'speaking'" />
          <Loading v-else class="rotating" />
          {{ status }}
        </div>
        <template v-if="!fault">
          <div v-if="stage === 'listening'" class="levels" aria-hidden="true">
            <i v-for="(level, i) in levels" :key="i" :style="{ height: (4 + 94 * level) + '%' }"></i>
          </div>
          <p>{{ stage === 'listening' ? '自然作答即可。停顿 2 至 3 秒后会自动转写，也可以手动结束录音。'
            : stage === 'speaking' ? '听完提问后，麦克风会自动开始收音。'
              : stage === 'transcribing' ? '回答已录制，请等待转写完成。' : '正在准备下一步，请保持设备连接。' }}</p>
          <div v-if="stage === 'listening'" class="audio-meter">
            <span>{{ voiced ? '正在收音' : '等待开口' }}</span>
            <time>剩余 {{ duration(Math.max(0, recordingLimit - Math.floor(answerSeconds))) }}</time>
          </div>
        </template>
      </section>
    </div>

    <footer class="room-controls">
      <button v-if="fault" type="button" class="room-action primary" aria-label="重试" @click="retry"><RefreshRight />重试</button>
      <template v-else>
        <button type="button" class="room-action" aria-label="暂停练习" title="暂停会释放设备，尚未提交的录音需要重录" @click="emit('pause')">
          <VideoPause />暂停练习
        </button>
        <button type="button" class="room-action primary" :disabled="stage !== 'listening' || !voiced" @click="finishAnswer">
          结束回答并转写
        </button>
      </template>
    </footer>
    <PracticeObservation v-if="observe && sessionId" :key="sessionId" :video="video" :session-id="sessionId"
      :active="active && videoReady" @signal="emit('signal', $event)" />
  </section>
</template>

<style scoped>
.oral-stage {
  position: absolute; inset: 0; background: var(--gx-night); color: white; overflow: hidden;
  display: grid; grid-template-rows: auto minmax(0, 1fr) auto; gap: clamp(14px, 2.5vh, 24px);
  padding: clamp(16px, 2.5vw, 36px) clamp(16px, 3vw, 44px) max(22px, env(safe-area-inset-bottom));
}
header, .room-name, .room-action, .room-controls, .camera span, .prompt-head, .room-status, .audio-meter {
  display: flex; align-items: center; gap: 10px;
}
header { gap: 18px; }
.room-name { min-width: 0; flex: 1; font-size: 16px; }
.room-name strong { text-overflow: ellipsis; white-space: nowrap; overflow: hidden; }
.room-name > span:last-child { padding-left: 16px; border-left: 1px solid #52638f; font-size: 14px; white-space: nowrap; }
.logo, .spark { display: grid; place-items: center; border-radius: 11px; flex: none; width: 38px; height: 38px; background: var(--gx-iris); }
.logo img, .spark img { width: 24px; }
.spark img { filter: brightness(0) invert(1); }
.clock, time { font: 14px var(--gx-mono); }
.clock::before, .audio-meter span::before {
  content: ''; display: inline-block; width: 8px; height: 8px; background: var(--gx-mint);
  border-radius: 50%; margin-right: 10px;
}
.live-grid { display: grid; grid-template-columns: minmax(0, 1.78fr) minmax(320px, 1fr); gap: 24px; min-height: 0; }
.camera, .prompt, .room-controls { border-radius: 18px; background: var(--gx-navy); }
.camera { position: relative; overflow: hidden; background: #0a142e; }
video { display: block; width: 100%; height: 100%; object-fit: cover; transform: scaleX(-1); }
.camera span {
  position: absolute; left: 22px; padding: 10px 14px; background: rgb(17 30 67 / 85%); border-radius: 10px;
  font-size: 13px; max-width: 88%; overflow-wrap: anywhere;
}
.preview { top: 22px; }
.name { bottom: 22px; }
svg { width: 1.2em; height: 1.2em; flex: none; }
.name svg, .listening .room-status svg { color: var(--gx-mint); }
.prompt { min-width: 0; min-height: 0; display: flex; flex-direction: column; gap: 22px; padding: clamp(18px, 2vw, 30px); overflow: auto; }
.prompt-head { font-size: 15px; }
.prompt-head > span:last-child { margin-left: auto; color: var(--gx-butter); font-size: 14px; }
.voice-progress { display: flex; gap: 4px; }
.voice-progress i { background: var(--gx-slate); height: 5px; border-radius: 5px; flex: 1; }
.voice-progress i.active { background: var(--gx-apricot); }
h2 { margin: 0; max-height: 42%; overflow-y: auto; min-height: 2em; font-size: clamp(18px, 1.8vw, 26px); line-height: 1.6; font-weight: 550; overflow-wrap: anywhere; }
.room-status { font-size: 17px; line-height: 1.6; }
h2 + .room-status { border-top: 1px solid var(--gx-slate); padding-top: 18px; }
.room-status.fault { color: var(--gx-butter); }
.levels { height: clamp(46px, 8vh, 88px); display: flex; align-items: center; gap: 4px; flex: none; }
.levels i { flex: 1; max-width: 5px; border-radius: 5px; background: var(--gx-mint); }
.prompt p { color: var(--gx-cloud); line-height: 1.8; font-size: 14px; margin: 0; }
.audio-meter { margin-top: auto; justify-content: space-between; font-size: 13px; }
.room-controls { gap: 16px; min-height: 88px; justify-content: center; padding: 12px; }
.room-action {
  min-height: 46px; border: 0; border-radius: 10px; font: 500 15px var(--gx-font); cursor: pointer; justify-content: center;
  color: white; background: var(--gx-slate); padding: 0 22px;
}
.room-action.primary { background: white; color: var(--gx-navy); }
.room-action.leave { padding: 0 16px; min-height: 42px; font-size: 14px; }
.room-action.leave:hover { background: var(--gx-danger); }
.room-action:disabled { opacity: .48; cursor: default; }
.room-action:focus-visible { outline: 3px solid white; outline-offset: 3px; }
.rotating { animation: rotate 1.8s linear infinite; }
@keyframes rotate { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .rotating { animation: none; } }
@media (max-width: 880px), (max-height: 600px) {
  .oral-stage { padding: 12px 14px max(12px, env(safe-area-inset-bottom)); gap: 12px; }
  .room-name strong { display: none; }
  .room-name > span:last-child { border: 0; padding: 0; }
  .logo, .spark { width: 30px; height: 30px; }
  .logo img, .spark img { width: 20px; }
  header, .room-controls, .live-grid { gap: 10px; }
  .room-controls { min-height: 56px; padding: 6px; }
  .room-action, .room-action.leave { font-size: 13px; gap: 6px; min-height: 42px; padding: 0 12px; }
  .prompt { padding: 14px; gap: 12px; }
  .prompt p { font-size: 13px; line-height: 1.6; }
  .room-status { font-size: 15px; }
  .levels { height: 44px; gap: 2px; }
  .preview { top: 12px; }
  .name { bottom: 12px; }
  .camera span { left: 12px; padding: 6px 10px; font-size: 12px; }
}
@media (max-width: 730px) and (orientation: portrait) {
  .live-grid { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) minmax(0, clamp(252px, 39vh, 340px)); }
  .prompt { gap: 9px; }
  .prompt h2 { font-size: 16px; min-height: 1.6em; }
  .prompt h2 + .room-status { border: 0; padding-top: 0; }
  .prompt .levels { height: 36px; }
  .prompt:has(h2) p { display: none; }
  .camera video { object-fit: cover; }
  .room-name { gap: 6px; }
}
@media (max-width: 730px) and (orientation: portrait) and (max-height: 650px) {
  .live-grid { grid-template-rows: minmax(0, 1fr) minmax(0, 218px); }
  .prompt-head, .voice-progress, .prompt p { display: none; }
}
@media (orientation: landscape) and (max-height: 490px) {
  .live-grid { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .prompt-head, .voice-progress, .prompt p { display: none; }
  .prompt { gap: 5px; padding: 8px 12px; }
  .prompt h2 { font-size: 14px; }
  .prompt h2 + .room-status { padding: 0; border: none; }
  .prompt .levels { height: 24px; }
  .audio-meter, time { font-size: 12px; }
}
</style>
