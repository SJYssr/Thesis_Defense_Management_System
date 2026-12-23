// Run after npm run build: CHROMIUM_BINARY=/path/to/chromium node scripts/verify-live-defense-browser.mjs
// Uses Chromium's fake camera, a synthetic microphone signal, and a local HTTP stub.
// OFFLINE_TTS=1 tests the bundled voice; OFFLINE_TTS=rate-limit tests its fallback after remote HTTP 429.
// OFFLINE_TTS=slow verifies an 8s neural response is used. timeout recovers the neural voice on the next question.
// server-only makes the standby worker fail before the server finally responds.
// native-failure checks enhanced Mandarin selection and server recovery from a failed device voice.
// device uses a 2.7s neural response, then switches to ordinary Mandarin after 4s on a slower turn.
// OFFLINE_TTS=leave closes the room before either voice has started.
// PLAYBACK_FAULT=missing-ended | suspended | stalled | leave-playing exercises the first question's Web Audio player.
// No real credentials, student material, or speech provider is required.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

const dist = fileURLToPath(new URL('../dist/', import.meta.url))
const profile = await mkdtemp(path.join(tmpdir(), 'practice-browser-'))
const user = { id: 17, username: 'test-student', real_name: '模拟学生', role: 'STUDENT' }
const calls = []
// PRACTICE_CONTROLS=1 exercises opt-in captions, pause/resume and early submission.
const controls = process.env.PRACTICE_CONTROLS === '1'
const offline = process.env.OFFLINE_TTS === '1'
const rateLimited = process.env.OFFLINE_TTS === 'rate-limit'
const serverOnly = process.env.OFFLINE_TTS === 'server-only'
const leaveEarly = process.env.OFFLINE_TTS === 'leave'
const slow = process.env.OFFLINE_TTS === 'slow'
const timeout = process.env.OFFLINE_TTS === 'timeout'
const nativeFailure = process.env.OFFLINE_TTS === 'native-failure'
const ordinaryVoice = process.env.OFFLINE_TTS === 'device'
const playbackFault = process.env.PLAYBACK_FAULT || ''
const deviceScript = `
    localStorage.setItem('user_info', ${JSON.stringify(JSON.stringify(user))});
    localStorage.setItem('access_token', 'fake.' + btoa(JSON.stringify({ sub: '17', exp: 4000000000 })) + '.fake');
    // Browser-provided cloud speech must never receive private question text.
    const remoteVoice = { lang: 'zh-CN', name: 'Natural', localService: false };
    const enhanced = { lang: 'zh-CN', name: '普通话（增强）', localService: true };
    const ordinary = { ...enhanced, name: '普通话' };
    const voices = ${nativeFailure} ? [remoteVoice, { ...enhanced, lang: 'zh-HK' }, ordinary, enhanced]
      : ${ordinaryVoice} ? [remoteVoice, ordinary] : [remoteVoice];
    Object.defineProperty(window.speechSynthesis, 'getVoices', { value: () => voices });
    window.attemptedDeviceVoices = [];
    if (${nativeFailure || ordinaryVoice}) window.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };
    Object.defineProperty(window.speechSynthesis, 'speak', { value: utterance => {
      if (!utterance.voice?.localService) window.practiceLeakedToCloudVoice = true;
      window.attemptedDeviceVoices.push({ name: utterance.voice?.name, lang: utterance.lang, text: utterance.text });
      if (${ordinaryVoice} && utterance.voice === ordinary) {
        const record = { start: performance.now(), seconds: 0.2 };
        window.questionAudio.push(record);
        utterance.onstart?.();
        setTimeout(() => { record.end = performance.now(); utterance.onend?.(); }, 200);
      } else queueMicrotask(() => utterance.onerror?.());
    } });
    window.questionAudio = [];
    const play = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (...args) {
      const record = { start: performance.now(), seconds: this.buffer.duration };
      window.questionAudio.push(record);
      this.addEventListener('ended', () => { record.end = performance.now(); }, { once:true });
      if (${JSON.stringify(playbackFault)} && window.questionAudio.length === 1) {
        window.firstPlayback = this;
        this.onended = null;
        if (${JSON.stringify(playbackFault)} !== 'missing-ended') void this.context.suspend();
        if (${JSON.stringify(playbackFault)} === 'stalled') {
          // Simulate devices that stop rendering while still reporting a running context.
          const state = Object.getOwnPropertyDescriptor(BaseAudioContext.prototype, 'state').get;
          Object.defineProperty(this.context, 'state', { get() {
            return state.call(this) === 'suspended' ? 'running' : state.call(this);
          } });
        }
      } else if (window.firstPlayback) {
        record.freshContext = this.context !== window.firstPlayback.context;
      }
      return play.apply(this, args);
    };
    window.recorderStarts = 0;
    window.recorderModuleLoads = [];
    const loadModule = Worklet.prototype.addModule;
    Worklet.prototype.addModule = function (url, ...args) {
      if (String(url).endsWith('/practice-audio/recorder.js')) window.recorderModuleLoads.push(performance.now());
      return loadModule.call(this, url, ...args);
    };
    const createInput = AudioContext.prototype.createMediaStreamSource;
    AudioContext.prototype.createMediaStreamSource = function (...args) {
      window.recorderStarts++;
      return createInput.apply(this, args);
    };
    if (${serverOnly}) {
      const OriginalWorker = window.Worker;
      window.Worker = class extends OriginalWorker {
        postMessage(...args) {
          if (typeof args[0] === 'string') { this.dispatchEvent(new ErrorEvent('error')); return; }
          super.postMessage(...args);
        }
      };
    }
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async constraints => {
      const stream = await original({ ...constraints, audio: false });
      const context = new AudioContext();
      await context.resume();
      const output = context.createMediaStreamDestination();
      const tone = context.createOscillator();
      const volume = context.createGain();
      volume.gain.value = 0;
      tone.connect(volume).connect(output);
      tone.start();
      stream.addTrack(output.stream.getAudioTracks()[0]);
      window.practiceTestDevices = stream;
      window.practiceTestSpeak = () => {
        volume.gain.setValueAtTime(0.2, context.currentTime);
        volume.gain.setValueAtTime(0, context.currentTime + 0.6);
      };
      return stream;
    };
  `
const opener = '先说说你的项目。它主要解决了什么问题？'
const followup = '权限变了以后，原先缓存的权限怎么失效？'
const summary = '模拟报告已经生成。'
let reportReads = 0
let allowReportFailure = false
let reportRequeued = false
let finished = false
let browser
let socket

function wave() {
  const pcm = Buffer.alloc(16000 * 2 / 3 | 0)
  for (let i = 0; i < pcm.length / 2; i++) pcm.writeInt16LE(Math.round(1800 * Math.sin(i * Math.PI / 18)), i * 2)
  const hdr = Buffer.alloc(44)
  hdr.write('RIFF'); hdr.writeUInt32LE(36 + pcm.length, 4); hdr.write('WAVEfmt ', 8)
  hdr.writeUInt32LE(16, 16); hdr.writeUInt16LE(1, 20); hdr.writeUInt16LE(1, 22)
  hdr.writeUInt32LE(16000, 24); hdr.writeUInt32LE(32000, 28); hdr.writeUInt16LE(2, 32); hdr.writeUInt16LE(16, 34)
  hdr.write('data', 36); hdr.writeUInt32LE(pcm.length, 40)
  return Buffer.concat([hdr, pcm])
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost')
  try {
    if (url.pathname.startsWith('/api/v1/')) {
      const endpoint = url.pathname.slice('/api/v1'.length)
      const ok = data => res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ code: 0, data }))
      const body = []
      for await (const chunk of req) body.push(chunk)
      calls.push({ endpoint, body: Buffer.concat(body).toString(), receivedAt: Date.now() })
      if (endpoint === '/auth/profile') return ok(user)
      if (endpoint === '/ai/documents') return ok({ total: 1, items: [{ practice_eligible: true }] })
      if (endpoint === '/ai/defense/sessions') return ok(finished ? [{ id: 42, status: 'FINISHED', question_count: 8, answered_count: 1 }] : [])
      if (endpoint === '/ai/defense/speech-capabilities') return ok({ speech: !offline, transcription: true, max_recording_seconds: 90 })
      if (endpoint === '/ai/defense/live/start') {
        await wait(900)
        return ok({ session_id: 42, finished: false, turn_no: 1, question: opener })
      }
      if (endpoint.endsWith('/speech')) {
        if (rateLimited) return res.writeHead(429, { 'Retry-After': '60' }).end()
        if (slow) await wait(8000)
        if (ordinaryVoice) await wait(endpoint.includes('/turns/1/') ? 2700 : 8000)
        if (serverOnly) await wait(17500)
        if (timeout && endpoint.includes('/turns/1/')) await wait(22000)
        if (leaveEarly) await wait(3500)
        return res.writeHead(200, { 'Content-Type': 'audio/wav' }).end(wave())
      }
      if (endpoint.endsWith('/transcription')) {
        assert.match(Buffer.concat(body).toString(), /answer\.wav.*?RIFF/s)
        return ok({ text: endpoint.includes('/turns/1/') ? '我用 Redis 缓存权限。' : '权限更新后，我会删除对应的缓存。' })
      }
      if (endpoint === '/ai/defense/sessions/42/live/advance') {
        const data = JSON.parse(Buffer.concat(body).toString())
        if (data.turn_no === 1) {
          assert.equal(data.answer, '我用 Redis 缓存权限。')
          return ok({ finished: false, turn_no: 2, question: followup, is_follow_up: true })
        }
        assert.equal(data.turn_no, 2)
        assert.equal(data.answer, '权限更新后，我会删除对应的缓存。')
        finished = true
        return ok({ finished: true })
      }
      if (endpoint === '/ai/defense/sessions/42/report') {
        reportReads++
        if (!allowReportFailure) return ok({ report_status: 'pending', session_id: 42 })
        if (!reportRequeued) return ok({ report_status: 'failed', session_id: 42 })
        return ok({ report_status: 'ready', score_basis: 'main_questions', overall_score: 83,
          summary, turns: [], dimension_scores: {}, strengths: [], weaknesses: [], suggestions: [], risky_questions: [] })
      }
      if (endpoint === '/ai/defense/sessions/42/report/retry') {
        reportRequeued = true
        return ok({})
      }
      return ok({ items: [], total: 0 })
    }
    const file = url.pathname.startsWith('/student/') || url.pathname === '/'
      ? path.join(dist, 'index.html') : path.join(dist, url.pathname)
    assert.ok(file.startsWith(dist))
    const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.svg': 'image/svg+xml' }
    const contents = await readFile(file)
    res.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream' })
      .end(file.endsWith('index.html') ? contents.toString().replace('<head>', '<head><script>' + deviceScript + '</script>') : contents)
  } catch (error) {
    if (!res.headersSent) res.writeHead(500)
    res.end(String(error))
  }
})

async function until(check, description, timeout = 15000) {
  const end = Date.now() + timeout
  do {
    const value = await check()
    if (value) return value
    await wait(35)
  } while (Date.now() < end)
  throw new Error('Timed out: ' + description)
}

try {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port
  let browserErrors = ''
  browser = spawn(process.env.CHROMIUM_BINARY || 'chromium', [
    '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--no-zygote',
    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
    '--autoplay-policy=no-user-gesture-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] })
  browser.stderr.setEncoding('utf8').on('data', data => { browserErrors += data })
  let spawnError
  browser.on('error', error => { spawnError = error })
  const cdpPort = await until(async () => {
    if (spawnError) throw spawnError
    if (browser.exitCode !== null) throw new Error(browserErrors)
    return (await readFile(path.join(profile, 'DevToolsActivePort'), 'utf8').catch(() => '')).split('\n')[0]
  }, 'Chromium debugging port')
  const pages = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json()
  socket = new WebSocket(pages.find(page => page.type === 'page').webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true })
    socket.addEventListener('error', reject, { once: true })
  })
  let id = 0
  function cdp(method, params = {}) {
    return new Promise((resolve, reject) => {
      const requestId = ++id
      const listener = ({ data }) => {
        const reply = JSON.parse(data)
        if (reply.id !== requestId) return
        socket.removeEventListener('message', listener)
        if (reply.error) reject(new Error(reply.error.message))
        else resolve(reply.result)
      }
      socket.addEventListener('message', listener)
      socket.send(JSON.stringify({ id: requestId, method, params }))
    })
  }
  async function evaluate(expression) {
    const response = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true, userGesture: true })
    if (response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description || response.exceptionDetails.text)
    return response.result.value
  }
  await cdp('Page.navigate', { url: `http://127.0.0.1:${port}/student/ai-defense?session=404` })
  const click = label => evaluate(`[...document.querySelectorAll('button')].find(x =>
    (x.textContent.trim() === ${JSON.stringify(label)} || x.getAttribute('aria-label') === ${JSON.stringify(label)}) && !x.disabled && getComputedStyle(x).visibility === 'visible')?.click() ?? true`)
  await until(() => evaluate('document.body?.innerText.includes("这场练习不可用")'), 'missing deep-linked session')
  assert.ok(await evaluate('!document.body.innerText.includes("开始视频答辩")'))
  await click('返回练习列表')
  await until(() => evaluate('document.body?.innerText.includes("开始视频答辩")'), 'student defense lobby')
  if (controls) {
    await evaluate('document.querySelector(\'input[aria-label="显示题目字幕"]\').click()')
    await until(() => evaluate('document.querySelector(\'input[aria-label="显示题目字幕"]\').checked'), 'caption preference')
  }
  await click('开始视频答辩')
  await until(() => evaluate("Boolean(document.querySelector('dialog[open] video')?.srcObject)"), 'camera self-view')
  assert.equal(await evaluate("document.querySelector('.oral-stage').dataset.phase"), 'waiting')
  const visible = () => evaluate("document.querySelector('dialog[open]')?.innerText")
  const phase = () => evaluate("document.querySelector('.oral-stage')?.dataset.phase")
  const checkRoom = async () => {
    assert.doesNotMatch(await visible(), new RegExp(`${opener}|${followup}|Redis`))
    assert.equal(await evaluate("!!document.querySelector('dialog textarea, dialog input')"), false)
  }
  if (controls) {
    await until(async () => await phase() === 'listening', 'initial capture')
    assert.ok((await visible()).includes(opener))
    assert.ok(await evaluate('document.querySelector("dialog .room-action.primary").disabled'))
    await click('暂停练习')
    await until(() => evaluate('!!document.querySelector(\'dialog [aria-label="已暂停答辩"]\')'), 'paused room')
    assert.ok(await evaluate('window.practiceTestDevices.getTracks().every(track => track.readyState === "ended")'))
    assert.equal(calls.filter(x => x.endpoint.endsWith('/transcription')).length, 0)
    await click('恢复视频答辩')
    await until(async () => await phase() === 'listening', 'resumed capture')
    await evaluate('window.practiceTestSpeak()')
    await until(() => evaluate('!document.querySelector("dialog .room-action.primary").disabled'), 'voice detected')
    await click('结束回答并转写')
    await until(async () => (await visible())?.includes(followup), 'follow-up caption')
    assert.ok(!(await visible()).includes('Redis'), 'transcripts remain private')
    assert.equal(calls.filter(x => x.endpoint.endsWith('/transcription')).length, 1)
    assert.equal(calls.filter(x => x.endpoint.endsWith('/live/advance')).length, 1)
    assert.equal(calls.filter(x => x.endpoint.endsWith('/live/start')).length, 1)
    await click('离开答辩')
    await until(() => evaluate('!document.querySelector("dialog[open]")'), 'exit after manual end')
    assert.ok(await evaluate('window.practiceTestDevices.getTracks().every(track => track.readyState === "ended")'))
    console.log('PASS — captions, silence protection, pause and release, resume, manual finish, single submission')
  } else if (leaveEarly) {
    await until(() => calls.some(c => c.endpoint.endsWith('/speech')), 'pending server speech')
    await click('离开答辩')
    await wait(3800)
    assert.ok(await evaluate('window.practiceTestDevices.getTracks().every(track => track.readyState === "ended")'))
    assert.equal(await evaluate('window.questionAudio.length'), 0, 'no stale server or standby audio after exit')
    assert.ok(!calls.some(c => c.endpoint.endsWith('/transcription')))
    console.log('PASS — leaving while both voices are pending cancels playback and releases devices')
  } else if (playbackFault === 'leave-playing') {
    await until(async () => await phase() === 'speaking', 'buffer playback before leaving')
    await click('离开答辩')
    await wait(2400)
    assert.equal(await phase(), undefined)
    assert.equal(await evaluate('window.firstPlayback.context.state'), 'closed')
    assert.equal(await evaluate('window.questionAudio.length'), 1)
    assert.equal(await evaluate('window.recorderStarts'), 0)
    assert.ok(await evaluate('window.practiceTestDevices.getTracks().every(track => track.readyState === "ended")'))
    assert.ok(!calls.some(c => c.endpoint.endsWith('/transcription')))
    console.log('PASS — leaving active playback cancels recovery and keeps the microphone closed')
  } else if (playbackFault === 'suspended' || playbackFault === 'stalled') {
    await until(async () => await phase() === 'fault', 'recoverable audio interruption')
    assert.equal(await evaluate('window.recorderStarts'), 0, 'never record after an incomplete question')
    assert.equal(await evaluate('window.firstPlayback.context.state'), 'closed')
    assert.ok(!calls.some(c => /transcription$|live\/advance$/.test(c.endpoint)))
    await click('重试')
    await until(async () => await phase() === 'listening', 'same question plays on a new context')
    assert.equal(await evaluate('window.questionAudio[1].freshContext'), true)
    assert.equal(await evaluate('window.recorderStarts'), 1)
    assert.deepEqual(calls.filter(c => c.endpoint.endsWith('/speech')).map(c => c.endpoint),
      Array(2).fill('/ai/defense/sessions/42/turns/1/speech'))
    await evaluate('window.practiceTestSpeak()')
    await until(() => calls.some(c => c.endpoint.endsWith('/live/advance')), 'single answer accepted')
    await click('离开答辩')
    assert.equal(calls.filter(c => c.endpoint.endsWith('/live/advance')).length, 1)
    console.log('PASS — frozen audio faults without recording, then a gesture replays the current turn once')
  } else {
    await verifyInterview()
  }

  async function verifyInterview() {
    await until(async () => await phase() === 'speaking', 'opener playback', 25000)
    await checkRoom()
    await until(async () => await phase() === 'listening', 'automatic recording')
    if (playbackFault === 'missing-ended') {
      assert.ok(await evaluate('window.questionAudio[0].end'), 'the source finished before microphone capture')
      assert.equal(await evaluate('window.recorderStarts'), 1)
    }
    await evaluate('window.practiceTestSpeak()')
    await until(async () => await phase() === 'speaking', 'answer-aware follow-up playback', 25000)
    await checkRoom()
    await until(async () => await phase() === 'listening', 'automatic recording of follow-up')
    assert.equal(await evaluate('window.questionAudio.length'), 2, 'each question plays once even if a late response arrives')
    await evaluate('window.practiceTestSpeak()')
    await until(() => evaluate("document.querySelector('dialog [aria-label=\"答辩已结束\"]') !== null"), 'finish while no report has been generated')
    assert.equal(reportReads, 0)
    assert.ok(await evaluate('window.practiceTestDevices.getTracks().every(track => track.readyState === "ended")'))
    assert.equal(calls.filter(x => x.endpoint === '/ai/defense/live/start').length, 1)
    assert.equal(calls.filter(x => x.endpoint.endsWith('/live/advance')).length, 2)
    assert.equal(calls.filter(x => x.endpoint.endsWith('/speech')).length, offline ? 0 : rateLimited ? 1 : 2)
    const playback = await evaluate('window.questionAudio.slice(0,2)')
    const recorderModuleLoads = await evaluate('window.recorderModuleLoads')
    assert.equal(recorderModuleLoads.length, 1, 'reuse the recording worklet across turns')
    assert.ok(recorderModuleLoads[0] < playback[0].end, 'prepare capture before the student can start replying')
    // Keep the two-sentence opener in one utterance. The completion announcement is separate.
    assert.ok(playback[0].end <= playback[1].start, 'one player at a time')
    for (const [index, entry] of playback.entries())
      assert.equal(Math.abs(entry.seconds - 1 / 3) < .01, !(offline || rateLimited || (ordinaryVoice && index === 1) || (timeout && index === 0)),
        'prefer the configured WAV within the wait budget and retry it after a single slow question')
    assert.ok(await evaluate('!window.practiceLeakedToCloudVoice'))
    if (nativeFailure) {
      const attempts = await evaluate('window.attemptedDeviceVoices.filter(v => v.text !== "本场模拟答辩已结束，谢谢你的回答。")')
      assert.deepEqual(attempts, [{ name: '普通话（增强）', lang: 'zh-CN', text: opener }])
    }
    if (ordinaryVoice) {
      const questions = await evaluate('window.attemptedDeviceVoices.filter(v => v.text !== "本场模拟答辩已结束，谢谢你的回答。").map(v => v.text)')
      assert.deepEqual(questions, [followup], 'ordinary Mandarin yields to a neural opener arriving after 2.7s')
      const speechRequests = calls.filter(call => call.endpoint.endsWith('/speech'))
      const timeOrigin = await evaluate('performance.timeOrigin')
      const delay = Math.round(timeOrigin + playback[1].start - speechRequests[1].receivedAt)
      assert.ok(delay >= 3800 && delay < 7000, `expected device fallback near 4s, got ${delay}ms`)
    }
    assert.equal(calls.filter(x => /generate$|\/answer$|\/next$/.test(x.endpoint)).length, 0)
    assert.deepEqual(await evaluate("performance.getEntriesByType('measure').filter(e => e.name.startsWith('practice:')).map(e => e.name)"),
      ['practice:devices-ready-to-question-audio-start', 'practice:endpoint-to-question-audio-start'])
    await click('查看练习报告')
    await until(() => evaluate('document.body?.innerText.includes("正在后台评阅")'), 'pending report UI')
    allowReportFailure = true
    await until(() => evaluate('document.body?.innerText.includes("后台评阅没有完成")'), 'failed report UI')
    await click('重试生成报告')
    await until(() => evaluate(`document.body?.innerText.includes(${JSON.stringify(summary)})`), 'ready report UI')
    assert.equal(calls.filter(x => x.endpoint.endsWith('/report/retry')).length, 1)
    assert.ok(await evaluate('document.body.innerText.includes("只按主问题计分")'))
    console.log('PASS — camera, two voice-only turns, timing, released devices, pending/failed/ready report, explicit retry')
  }
} finally {
  socket?.close()
  if (browser && browser.exitCode === null && browser.pid) {
    browser.kill()
    await new Promise(resolve => browser.once('exit', resolve))
  }
  server.closeAllConnections()
  server.close()
  await rm(profile, { recursive: true, force: true })
}
