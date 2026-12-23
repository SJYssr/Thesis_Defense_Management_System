// Exercises the actual audio worklet without requiring a physical microphone.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import vm from 'node:vm'

const worklet = await readFile(new URL('../public/practice-audio/recorder.js', import.meta.url), 'utf8')
for (const sampleRate of [16000, 44100, 48000]) {
  let Recorder
  const frames = []
  const scope = {
    sampleRate, AudioWorkletProcessor: class {
      port = { postMessage: pcm => frames.push(pcm) }
    },
    registerProcessor: (_, type) => { Recorder = type },
  }
  vm.runInNewContext(worklet, scope)
  const capture = (maxSeconds = 1) => new Recorder({ processorOptions: { maxSeconds } })
  const feed = (recorder, seconds, amplitude) => {
    const block = new Float32Array(128).fill(amplitude)
    for (let i = 0; i < seconds * sampleRate; i += block.length) recorder.process([[block]])
  }
  const full = capture()
  const signal = new Float32Array(128).fill(0.5)
  for (let i = 0; i < sampleRate + 128; i += signal.length) full.process([[signal]])
  assert.equal(frames.length, 1)
  assert.equal(frames[0].length, 16000)
  assert.ok(frames[0].every(value => value === 16384))

  const partial = capture()
  partial.process([[new Float32Array(sampleRate / 2).fill(-1)]])
  partial.port.onmessage({ data: 'finish' })
  partial.port.onmessage({ data: 'finish' })
  assert.equal(frames.length, 2)
  assert.equal(frames[1].length, 8000)
  assert.ok(frames[1].every(value => value === -32768))

  const spoken = capture(25)
  feed(spoken, 8, 0)
  feed(spoken, 0.6, 0.08)
  feed(spoken, 2, 0)
  assert.equal(frames.length, 2, 'a short thinking pause must not submit the answer')
  feed(spoken, 1, 0.15)
  feed(spoken, 3.2, 0)
  assert.equal(frames.length, 3, 'finished speech is submitted once after silence')
  assert.ok(frames[2].length < 8 * 16000, 'exclude thinking time before speech')
  assert.ok(frames[2].some(value => value > 4000), 'include speech after the pause')
  const answer = frames[2]
  const endOfSpeech = answer.findLastIndex(value => value > 4000) + 1
  assert.ok(Math.abs((answer.length - endOfSpeech) * 2 - 16000) <= 2,
    'the WAV keeps 0.5 seconds of trailing 16 kHz PCM16 (16,000 bytes)')
  const firstWord = answer.findIndex(value => value > 1000)
  const firstPause = answer.subarray(firstWord).findIndex(value => value === 0) + firstWord
  const nextWord = answer.subarray(firstPause).findIndex(value => value > 4000)
  assert.ok(firstWord >= 0 && nextWord >= 1.99 * 16000, 'retain the full pause between words')

  const quiet = capture(15)
  feed(quiet, 20, 0)
  feed(quiet, 0.025, 0.12)  // microphone transient
  feed(quiet, 21, 0)
  assert.equal(frames.length, 4)
  assert.equal(frames[3].length, 0, 'silence and brief transients cannot become an answer')
  const limited = capture(2)
  feed(limited, 1, 0.15)
  feed(limited, 1.2, 0)
  assert.equal(frames[4].byteLength, 2 * 16000 * 2,
    'reaching the duration cap without a silence endpoint retains all PCM bytes')

  const fluent = capture(20)
  feed(fluent, 1.5, 0.12)
  feed(fluent, 2.14, 0)
  assert.equal(frames.length, 5, 'a two-second pause always allows time to continue')
  feed(fluent, 0.025, 0.2) // a tap after the answer should not restart the entire silence window
  feed(fluent, 0.09, 0)
  assert.equal(frames.length, 6, 'fluent answers finish around 2.2 seconds even with a tap')

  const hesitant = capture(20)
  feed(hesitant, 0.4, 0.1)
  feed(hesitant, 2.6, 0)
  assert.equal(frames.length, 6, 'a brief opening hesitation retains the longer thinking window')
  feed(hesitant, 1, 0.12)
  feed(hesitant, 2.6, 0)
  assert.equal(frames.length, 6, 'keep a longer window for a speaker who has used long pauses')
  feed(hesitant, 0.5, 0)
  assert.equal(frames.length, 7)

  const resuming = capture(20)
  feed(resuming, 1.2, 0.12)
  feed(resuming, 2.17, 0)
  feed(resuming, 0.25, 0.08)
  assert.equal(frames.length, 7, 'speech restarting across the endpoint must not be interrupted')
  feed(resuming, 0.65, 0.006) // softer final syllable, below the normal onset threshold
  feed(resuming, 3.1, 0)
  assert.equal(frames.length, 8)
  const tail = frames[7]
  assert.ok(tail.filter(sample => sample === Math.round(0.006 * 32767)).length >= 0.64 * 16000,
    'a soft ending is preserved in the submitted recording')

  const manual = new Recorder({ processorOptions: { maxSeconds: 20, meter: true } })
  feed(manual, 0.5, 0)
  const silent = frames.splice(8)
  assert.ok(silent.length >= 5 && silent.every(x => x.type === 'level' && !x.started && x.rms === 0))
  feed(manual, 1, 0.12)
  const levels = frames.splice(8)
  assert.ok(levels.length <= 13 && levels.some(x => x.started && x.rms > 0.11 && x.seconds > 0.5))
  manual.port.onmessage({ data: 'finish' })
  manual.port.onmessage({ data: 'finish' })
  feed(manual, 1, 0.12)
  assert.equal(frames.length, 9, 'manual finish emits a single recording and stops the meter')
  assert.ok(frames[8].length > 15000 && frames[8].length < 25000)
}
console.log('PASS — 16/44.1/48 kHz capture, onset, pause adaptation, transients, soft endings and silence timeout')
