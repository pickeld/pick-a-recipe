import assert from 'node:assert/strict'
import { afterEach, describe, it } from 'node:test'

import { receive, setAdapter, type BridgeEnvelope } from './native/bridge.ts'
import { VoiceError, platform, voiceListenTimeoutMs, voiceSpeakTimeoutMs } from './platform.ts'

const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')

function stubUa(ua: string) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent: ua }, configurable: true, writable: true })
  const win: Record<string, unknown> = { location: { href: 'https://recipes.example/cook/1' } }
  win.top = win
  globals.window = win
}

function stubApp(bridge: number, respond: (message: BridgeEnvelope) => Record<string, unknown> | undefined = () => ({ ok: true })) {
  stubUa(`X PickARecipeApp/9 (android; bridge ${bridge})`)
  const sent: BridgeEnvelope[] = []
  setAdapter({
    isAvailable: () => true,
    send(message) {
      sent.push(message)
      const data = respond(message)
      if (data) queueMicrotask(() => receive({ id: message.id, component: message.component, event: message.event, data }))
    },
  })
  return sent
}

const code = (expected: string) => (error: unknown) => error instanceof VoiceError && error.code === expected

afterEach(() => {
  setAdapter(null)
  delete globals.window
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('platform.voice', () => {
  it('is available only from bridge level 4, and only in the app', () => {
    stubApp(3)
    assert.equal(platform.voice.isAvailable(), false)
    stubApp(4)
    assert.equal(platform.voice.isAvailable(), true)
    stubUa('Mozilla/5.0')
    assert.equal(platform.voice.isAvailable(), false)
    assert.equal(platform.voice.stop(), false)
  })

  it('reads the status for a language', async () => {
    const sent = stubApp(4, () => ({ ok: true, speak: true, listen: false, permission: 'denied', listenReason: 'permission', modelDownload: false }))
    assert.deepEqual(await platform.voice.status('he'), { speak: true, listen: false, permission: 'denied', listenReason: 'permission', modelDownload: false })
    assert.equal(sent[0].event, 'status')
    assert.equal(sent[0].data.lang, 'he')
  })

  it('reads anything unexpected as unable, and an app without the status as nothing', async () => {
    stubApp(4, () => ({ ok: true, speak: 'yes', listen: false, permission: 'maybe', listenReason: 'odd' }))
    assert.deepEqual(await platform.voice.status('en'), { speak: false, listen: false, permission: 'default', listenReason: 'unsupported', modelDownload: false })
    stubApp(4, () => ({ ok: true, speak: true, listen: true, listenReason: 'no_model' }))
    assert.equal((await platform.voice.status('en')).listenReason, 'ok')
    stubApp(3)
    assert.equal((await platform.voice.status('en')).speak, false)
  })

  it('speaks at most 4000 characters, waiting as long as the speech may take', async () => {
    const sent = stubApp(4, () => ({ ok: true, interrupted: true }))
    assert.deepEqual(await platform.voice.speak('x'.repeat(5000), 'en'), { interrupted: true })
    assert.equal(String(sent[0].data.text).length, 4000)
    assert.equal(voiceSpeakTimeoutMs('abc'), 5360)
    assert.equal(voiceSpeakTimeoutMs('x'.repeat(4000)), 180000)
  })

  it('listens within 1 to 15 s and returns the transcripts', async () => {
    const sent = stubApp(4, () => ({ ok: true, transcript: 'next', alternatives: ['necks', 3] }))
    assert.deepEqual(await platform.voice.listen('en', 60000), { transcript: 'next', alternatives: ['necks'] })
    assert.equal(sent[0].data.maxMs, 15000)
    await platform.voice.listen('en', 10)
    assert.equal(sent[1].data.maxMs, 1000)
    assert.equal(voiceListenTimeoutMs(6000), 126000)
  })

  it('passes the app error code on, and turns anything else into failed', async () => {
    stubApp(4, () => ({ ok: false, error: 'permission_denied' }))
    await assert.rejects(platform.voice.listen('he', 6000), code('permission_denied'))
    stubApp(4, () => ({ ok: false, error: 'weird' }))
    await assert.rejects(platform.voice.speak('hi', 'en'), code('failed'))
    stubApp(3)
    await assert.rejects(platform.voice.speak('hi', 'en'), code('unavailable'))
  })

  it('posts stop and openSettings, and waits for downloadModel to start', async () => {
    const sent = stubApp(4)
    assert.equal(platform.voice.stop(), true)
    assert.equal(platform.voice.openSettings(), true)
    await platform.voice.downloadModel('he')
    assert.deepEqual(sent.map((m) => m.event), ['stop', 'openSettings', 'downloadModel'])
    assert.equal(sent[2].data.lang, 'he')
  })
})
