import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { VoiceError, type VoiceErrorCode, type VoiceHeard, type VoiceLang, type VoiceStatus } from './platform.ts'
import {
  AUTO_LISTEN_MS,
  STATUS_RECHECK_MS,
  TAP_LISTEN_MS,
  createVoiceMachine,
  hintView,
  stepPlan,
  voiceNote,
  watchHidden,
  watchStatus,
  type VoiceHint,
  type VoiceHost,
  type VoicePort,
  type VoiceState,
} from './voice-cook-machine.ts'

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void; reject: (error: unknown) => void }
function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

const flush = () => new Promise<void>((resolve) => setImmediate(resolve))

const STATUS: VoiceStatus = { speak: true, listen: true, permission: 'granted', listenReason: 'ok', modelDownload: false }

/** A fake `platform.voice`: every call is recorded and stays pending until the test settles it. */
function fakeVoice() {
  const calls: string[] = []
  const speaks: { text: string; lang: VoiceLang; reply: Deferred<{ interrupted: boolean }> }[] = []
  const listens: { lang: VoiceLang; maxMs: number; reply: Deferred<VoiceHeard> }[] = []
  const statuses: { lang: VoiceLang; reply: Deferred<VoiceStatus> }[] = []
  const port: VoicePort = {
    status(lang) {
      calls.push(`status:${lang}`)
      const reply = deferred<VoiceStatus>()
      statuses.push({ lang, reply })
      return reply.promise
    },
    speak(text, lang) {
      calls.push(`speak:${text}`)
      const reply = deferred<{ interrupted: boolean }>()
      speaks.push({ text, lang, reply })
      return reply.promise
    },
    listen(lang, maxMs) {
      calls.push(`listen:${maxMs}`)
      const reply = deferred<VoiceHeard>()
      listens.push({ lang, maxMs, reply })
      return reply.promise
    },
    stop() {
      calls.push('stop')
      return true
    },
  }
  return { port, calls, speaks, listens, statuses }
}

function setup(overrides: Partial<VoiceHost> = {}) {
  const voice = fakeVoice()
  const seen = {
    states: [] as VoiceState[],
    hints: [] as (VoiceHint | null)[],
    heard: [] as string[],
    replies: [] as string[],
    statuses: [] as VoiceStatus[],
    moves: [] as number[],
  }
  let status: VoiceStatus | null = STATUS
  const host: VoiceHost = {
    lang: () => 'en',
    status: () => status,
    canCheckStatus: () => true,
    setStatus: (next) => { seen.statuses.push(next) },
    setState: (next) => { seen.states.push(next) },
    setHint: (next) => { seen.hints.push(next) },
    setHeard: (next) => { seen.heard.push(next) },
    setReply: (next) => { seen.replies.push(next) },
    go: (delta) => { seen.moves.push(delta) },
    stepSpeech: () => 'Chop the onion',
    timerReply: (start) => (start ? 'Timer started' : 'Timer paused'),
    howMuchReply: (query) => `2 cups ${query}`,
    helpReply: () => 'Say next or back',
    ...overrides,
  }
  const machine = createVoiceMachine(voice.port, () => host)
  const state = () => seen.states.at(-1)
  const hint = () => seen.hints.at(-1) ?? null
  const setStatus = (next: VoiceStatus | null) => { status = next }
  return { machine, voice, seen, state, hint, setStatus }
}

const heard = (transcript: string, alternatives: string[] = []): VoiceHeard => ({ transcript, alternatives })

describe('voice cook machine: speaking', () => {
  it('goes idle -> speaking -> idle', async () => {
    const { machine, voice, seen } = setup()
    const done = machine.speak('Chop the onion')
    assert.deepEqual(seen.states, ['speaking'])
    assert.equal(voice.speaks[0].text, 'Chop the onion')
    assert.equal(voice.speaks[0].lang, 'en')
    voice.speaks[0].reply.resolve({ interrupted: false })
    await done
    assert.deepEqual(seen.states, ['speaking', 'idle'])
    assert.deepEqual(voice.calls, ['speak:Chop the onion'])
  })

  it('speaks in the language the host reports at call time', async () => {
    let lang: VoiceLang = 'en'
    const { machine, voice } = setup({ lang: () => lang })
    lang = 'he'
    void machine.speak('חתכו בצל')
    assert.equal(voice.speaks[0].lang, 'he')
  })

  it('opens the auto-listen window after a step is read, unless the reading was interrupted', async () => {
    const { machine, voice, seen } = setup()
    const done = machine.speak('Step one', true)
    voice.speaks[0].reply.resolve({ interrupted: false })
    await done
    assert.equal(voice.listens.length, 1)
    assert.equal(voice.listens[0].maxMs, AUTO_LISTEN_MS)
    assert.equal(seen.states.at(-1), 'listening')

    const second = setup()
    const again = second.machine.speak('Step one', true)
    second.voice.speaks[0].reply.resolve({ interrupted: true })
    await again
    assert.equal(second.voice.listens.length, 0)
    assert.equal(second.state(), 'idle')
  })

  it('shows a hint when the speak itself fails', async () => {
    const { machine, voice, hint, state } = setup()
    const done = machine.speak('Step')
    voice.speaks[0].reply.reject(new VoiceError('busy'))
    await done
    assert.equal(state(), 'idle')
    assert.equal(hint(), 'busy')
  })

  it('a step change during speech starts a new reading and drops the old reply', async () => {
    const { machine, voice, seen } = setup()
    const first = machine.speak('Step one', true)
    const second = machine.speak('Step two', true)
    assert.deepEqual(voice.calls, ['speak:Step one', 'speak:Step two'])
    // The app answers the first speak as interrupted once the second starts; that reply belongs to an older turn.
    voice.speaks[0].reply.resolve({ interrupted: true })
    await first
    assert.deepEqual(seen.states, ['speaking', 'speaking'])
    voice.speaks[1].reply.resolve({ interrupted: false })
    await second
    assert.equal(voice.listens.length, 1, 'only the newest reading opens the window')
  })

  it('drops a stale speak failure', async () => {
    const { machine, voice, seen } = setup()
    const first = machine.speak('Step one')
    void machine.speak('Step two')
    voice.speaks[0].reply.reject(new VoiceError('failed'))
    await first
    assert.deepEqual(seen.hints, [])
    assert.deepEqual(seen.states, ['speaking', 'speaking'])
  })
})

describe('voice cook machine: listening', () => {
  it('goes idle -> listening -> processing -> acting, for a move', async () => {
    const { machine, voice, seen } = setup()
    const done = machine.listen(TAP_LISTEN_MS)
    assert.deepEqual(seen.states, ['listening'])
    assert.deepEqual(seen.hints, [null], 'an old hint is cleared')
    assert.deepEqual(seen.heard, [''])
    assert.deepEqual(seen.replies, [''])
    voice.listens[0].reply.resolve(heard('next'))
    await done
    assert.deepEqual(seen.states, ['listening', 'processing', 'idle'])
    assert.deepEqual(seen.heard, ['', 'next'])
    assert.deepEqual(seen.moves, [1])
  })

  it('moves back', async () => {
    const { machine, voice, seen } = setup()
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('back'))
    await done
    assert.deepEqual(seen.moves, [-1])
  })

  it('acts on the first alternative that parses', async () => {
    const { machine, voice, seen } = setup()
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('nest', ['next']))
    await done
    assert.deepEqual(seen.heard.at(-1), 'nest', 'shows the top transcript')
    assert.deepEqual(seen.moves, [1])
  })

  it('answers aloud when the app can speak: processing -> answering -> speaking -> idle', async () => {
    const { machine, voice, seen } = setup()
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('repeat'))
    await done
    assert.deepEqual(seen.replies.at(-1), 'Chop the onion')
    assert.deepEqual(seen.states, ['listening', 'processing', 'speaking'])
    voice.speaks[0].reply.resolve({ interrupted: false })
    await flush()
    assert.equal(seen.states.at(-1), 'idle')
    assert.equal(voice.listens.length, 1, 'an answer never reopens the mic')
  })

  it('answers on screen only when the app cannot speak', async () => {
    const { machine, voice, seen, setStatus } = setup()
    setStatus({ ...STATUS, speak: false })
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('what can I say'))
    await done
    assert.equal(seen.replies.at(-1), 'Say next or back')
    assert.deepEqual(seen.states, ['listening', 'processing', 'idle'])
    assert.equal(voice.speaks.length, 0)
  })

  it('answers how much, timers and help through the host', async () => {
    for (const [said, reply] of [
      ['how much flour', '2 cups flour'],
      ['start timer', 'Timer started'],
      ['pause timer', 'Timer paused'],
      ['banana', 'Say next or back'],
    ]) {
      const { machine, voice, seen, setStatus } = setup()
      setStatus({ ...STATUS, speak: false })
      const done = machine.listen(TAP_LISTEN_MS)
      voice.listens[0].reply.resolve(heard(said))
      await done
      assert.equal(seen.replies.at(-1), reply, said)
    }
  })

  it('shows timerFailed when the timer cannot be changed', async () => {
    const { machine, voice, seen, hint, state } = setup({ timerReply: () => { throw new Error('storage full') } })
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('start timer'))
    await done
    assert.equal(state(), 'idle')
    assert.equal(hint(), 'timerFailed')
    assert.deepEqual(seen.replies, [''])
  })

  it('a spoken stop halts: stop is sent and the state goes idle', async () => {
    const { machine, voice, state } = setup()
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('stop'))
    await done
    assert.deepEqual(voice.calls, [`listen:${TAP_LISTEN_MS}`, 'stop'])
    assert.equal(state(), 'idle')
  })
})

describe('voice cook machine: errors', () => {
  const failWith = async (error: unknown, quiet = false, overrides: Partial<VoiceHost> = {}) => {
    const t = setup(overrides)
    const done = t.machine.listen(quiet ? AUTO_LISTEN_MS : TAP_LISTEN_MS, quiet)
    t.voice.listens[0].reply.reject(error)
    await done
    return t
  }

  for (const code of ['no_match', 'timeout', 'busy', 'failed'] as const) {
    it(`shows ${code} after a tapped listen`, async () => {
      const { state, hint, voice } = await failWith(new VoiceError(code))
      assert.equal(state(), 'idle')
      assert.equal(hint(), code)
      assert.equal(voice.statuses.length, 0, 'no status re-check')
    })
  }

  for (const code of ['permission_denied', 'unavailable'] as const) {
    it(`shows ${code} and re-checks the status`, async () => {
      const { state, hint, voice } = await failWith(new VoiceError(code))
      assert.equal(state(), 'idle')
      assert.equal(hint(), code)
      assert.deepEqual(voice.statuses.map((s) => s.lang), ['en'])
    })
  }

  it('does not re-check the status before the recipe has loaded', async () => {
    const { voice, hint } = await failWith(new VoiceError('permission_denied'), false, { canCheckStatus: () => false })
    assert.equal(hint(), 'permission_denied')
    assert.equal(voice.statuses.length, 0)
  })

  it('reads anything that is not a VoiceError as failed', async () => {
    const { hint } = await failWith(new Error('boom'))
    assert.equal(hint(), 'failed')
  })

  it('shows no hint for stopped', async () => {
    const { seen, state } = await failWith(new VoiceError('stopped'))
    assert.equal(state(), 'idle')
    assert.deepEqual(seen.hints, [null])
  })

  for (const code of ['timeout', 'no_match'] as const) {
    it(`the auto-listen window swallows ${code}`, async () => {
      const { seen, state } = await failWith(new VoiceError(code), true)
      assert.equal(state(), 'idle')
      assert.deepEqual(seen.hints, [null])
    })
  }

  for (const code of ['permission_denied', 'unavailable', 'busy', 'failed'] as const satisfies readonly VoiceErrorCode[]) {
    it(`the auto-listen window still shows ${code}`, async () => {
      const { hint } = await failWith(new VoiceError(code), true)
      assert.equal(hint(), code)
    })
  }
})

describe('voice cook machine: turns', () => {
  it('a mic tap during speech stops the speech and listens', async () => {
    const { machine, voice, seen } = setup()
    const reading = machine.speak('Step one', true)
    machine.tapMic('speaking')
    assert.deepEqual(voice.calls, ['speak:Step one', `listen:${TAP_LISTEN_MS}`])
    assert.equal(seen.states.at(-1), 'listening')
    // The app interrupts the speech for the listen; the reply is for an older turn.
    voice.speaks[0].reply.resolve({ interrupted: true })
    await reading
    assert.equal(seen.states.at(-1), 'listening')
    assert.equal(voice.listens.length, 1)
  })

  it('a mic tap while listening halts', () => {
    const { machine, voice, state } = setup()
    void machine.listen(TAP_LISTEN_MS)
    machine.tapMic('listening')
    assert.deepEqual(voice.calls, [`listen:${TAP_LISTEN_MS}`, 'stop'])
    assert.equal(state(), 'idle')
  })

  it('a speak while a listen is open sends stop first and drops the stale listen reply', async () => {
    const { machine, voice, seen } = setup()
    const window = machine.listen(AUTO_LISTEN_MS, true)
    void machine.speak('Step two')
    assert.deepEqual(voice.calls, [`listen:${AUTO_LISTEN_MS}`, 'stop', 'speak:Step two'])
    voice.listens[0].reply.reject(new VoiceError('stopped'))
    await window
    assert.deepEqual(seen.states, ['listening', 'speaking'])
    // Even a late transcript from that listen is dropped.
    const late = setup()
    const open = late.machine.listen(AUTO_LISTEN_MS, true)
    void late.machine.speak('Step two')
    late.voice.listens[0].reply.resolve(heard('next'))
    await open
    assert.deepEqual(late.seen.moves, [])
    assert.deepEqual(late.seen.heard, [''])
  })

  it('a speak after a finished listen does not send stop', async () => {
    const { machine, voice, setStatus } = setup()
    setStatus({ ...STATUS, speak: false })
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.resolve(heard('next'))
    await done
    void machine.speak('Step two')
    assert.deepEqual(voice.calls, [`listen:${TAP_LISTEN_MS}`, 'speak:Step two'])
  })

  it('halt (toggle off, page hidden) sends stop and drops the pending reply', async () => {
    const { machine, voice, seen } = setup()
    const reading = machine.speak('Step one', true)
    machine.halt()
    assert.deepEqual(voice.calls, ['speak:Step one', 'stop'])
    assert.equal(seen.states.at(-1), 'idle')
    voice.speaks[0].reply.resolve({ interrupted: false })
    await reading
    assert.equal(voice.listens.length, 0)
    assert.deepEqual(seen.states, ['speaking', 'idle'])
  })

  it('release (leaving, voice off) sends stop without touching state', async () => {
    const { machine, voice, seen } = setup()
    const window = machine.listen(TAP_LISTEN_MS)
    machine.release()
    assert.deepEqual(voice.calls, [`listen:${TAP_LISTEN_MS}`, 'stop'])
    assert.deepEqual(seen.states, ['listening'])
    voice.listens[0].reply.resolve(heard('next'))
    await window
    assert.deepEqual(seen.moves, [])
    assert.deepEqual(seen.states, ['listening'])
  })

  it('after release a new speak does not send a second stop', () => {
    const { machine, voice } = setup()
    void machine.listen(TAP_LISTEN_MS)
    machine.release()
    void machine.speak('Step')
    assert.deepEqual(voice.calls, [`listen:${TAP_LISTEN_MS}`, 'stop', 'speak:Step'])
  })
})

describe('voice cook machine: status', () => {
  it('applies a status reply', async () => {
    const { machine, voice, seen } = setup()
    machine.checkStatus('he')
    assert.equal(voice.statuses[0].lang, 'he')
    voice.statuses[0].reply.resolve(STATUS)
    await flush()
    assert.deepEqual(seen.statuses, [STATUS])
  })

  it('only the newest status reply applies, whatever order they land in', async () => {
    const { machine, voice, seen } = setup()
    machine.checkStatus('en')
    machine.checkStatus('he')
    const newest = { ...STATUS, listen: false, listenReason: 'no_model' as const }
    voice.statuses[1].reply.resolve(newest)
    voice.statuses[0].reply.resolve(STATUS)
    await flush()
    assert.deepEqual(seen.statuses, [newest])
  })

  it('a first answer with neither speak nor listen is asked again once, later', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { machine, voice, seen } = setup()
    const none = { ...STATUS, speak: false, listen: false, listenReason: 'unsupported' as const }
    machine.checkStatus('en')
    voice.statuses[0].reply.resolve(none)
    await flush()
    assert.equal(voice.statuses.length, 1)
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 2)
    voice.statuses[1].reply.resolve(none)
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 2)
    assert.deepEqual(seen.statuses, [none, none])
  })

  it('speak:false is asked again once even while listen works (a speech engine still binding)', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { machine, voice } = setup()
    machine.checkStatus('en')
    voice.statuses[0].reply.resolve({ ...STATUS, speak: false, listen: true })
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 2)
  })

  it('a speak that finds no engine earns a fresh re-check after the first one was spent', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { machine, voice } = setup()
    const muted = { ...STATUS, speak: false, listen: true }
    machine.checkStatus('en')
    voice.statuses[0].reply.resolve(muted)
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    voice.statuses[1].reply.resolve(muted)
    await flush()
    // The re-check is spent; a speak then finds the engine gone (QA: TTS force-stopped mid-step).
    const done = machine.speak('Step')
    voice.speaks[0].reply.reject(new VoiceError('unavailable'))
    await done
    assert.equal(voice.statuses.length, 3)
    voice.statuses[2].reply.resolve(muted)
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 4)
    voice.statuses[3].reply.resolve(STATUS)
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 4)
  })

  it("a listen's unavailable does not re-arm the speech re-check (the recognizer, not the engine)", async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { machine, voice } = setup()
    const muted = { ...STATUS, speak: false, listen: true }
    machine.checkStatus('en')
    voice.statuses[0].reply.resolve(muted)
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    voice.statuses[1].reply.resolve(muted)
    await flush()
    const done = machine.listen(TAP_LISTEN_MS)
    voice.listens[0].reply.reject(new VoiceError('unavailable'))
    await done
    assert.equal(voice.statuses.length, 3)
    voice.statuses[2].reply.resolve(muted)
    await flush()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 3)
  })

  it('a re-armed re-check replaces the pending one, so cancelStatus leaves no timer behind', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { machine, voice } = setup()
    const muted = { ...STATUS, speak: false, listen: true }
    machine.checkStatus('en')
    voice.statuses[0].reply.resolve(muted)
    await flush()
    const done = machine.speak('Step')
    voice.speaks[0].reply.reject(new VoiceError('unavailable'))
    await done
    voice.statuses[1].reply.resolve(muted)
    await flush()
    machine.cancelStatus()
    t.mock.timers.tick(STATUS_RECHECK_MS * 2)
    assert.equal(voice.statuses.length, 2)
  })

  it('cancelStatus also cancels a pending re-check', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { machine, voice } = setup()
    machine.checkStatus('en')
    voice.statuses[0].reply.resolve({ ...STATUS, speak: false, listen: false, listenReason: 'unsupported' })
    await flush()
    machine.cancelStatus()
    t.mock.timers.tick(STATUS_RECHECK_MS)
    assert.equal(voice.statuses.length, 1)
  })

  it('cancelStatus drops a reply still on its way', async () => {
    const { machine, voice, seen } = setup()
    machine.checkStatus('en')
    machine.cancelStatus()
    voice.statuses[0].reply.resolve(STATUS)
    await flush()
    assert.deepEqual(seen.statuses, [])
  })

  it('refresh asks for the host language once it can', () => {
    let can = false
    const { machine, voice } = setup({ lang: () => 'he', canCheckStatus: () => can })
    machine.refresh()
    assert.equal(voice.statuses.length, 0)
    can = true
    machine.refresh()
    assert.deepEqual(voice.statuses.map((s) => s.lang), ['he'])
  })
})

describe('stepPlan', () => {
  const plan = (status: VoiceStatus | null, autoListen = false, finished = false, stepSpeech = 'Step') =>
    stepPlan({ status, stepSpeech, autoListen, finished })

  it('waits for a status and for something to say', () => {
    assert.equal(plan(null), null)
    assert.equal(plan(STATUS, true, false, ''), null)
  })

  it('reads the step, and listens after it only with auto-listen on', () => {
    assert.deepEqual(plan(STATUS), { speak: true, listen: false })
    assert.deepEqual(plan(STATUS, true), { speak: true, listen: true })
  })

  it('never listens after the last step, or when the app cannot listen', () => {
    assert.deepEqual(plan(STATUS, true, true), { speak: true, listen: false })
    assert.deepEqual(plan({ ...STATUS, listen: false }, true), { speak: true, listen: false })
  })

  it('listens only when the app can listen but not speak', () => {
    assert.deepEqual(plan({ ...STATUS, speak: false }, true), { speak: false, listen: true })
    assert.deepEqual(plan({ ...STATUS, speak: false }, false), { speak: false, listen: false })
  })
})

describe('voiceNote', () => {
  const off = (listenReason: VoiceStatus['listenReason'], modelDownload = false): VoiceStatus =>
    ({ ...STATUS, listen: false, listenReason, modelDownload })

  it('says nothing while the mic is offered or before a status', () => {
    assert.equal(voiceNote(null), null)
    assert.equal(voiceNote(STATUS), null)
  })

  it('offers Download for a missing model only when the app can fetch it', () => {
    assert.deepEqual(voiceNote(off('no_model', true)), { message: 'noModel', action: 'download' })
    assert.deepEqual(voiceNote(off('no_model', false)), { message: 'noModel', action: null })
  })

  it('offers Open settings for a refused microphone', () => {
    assert.deepEqual(voiceNote(off('permission')), { message: 'micOff', action: 'openSettings' })
  })

  it('reads anything else as unsupported', () => {
    assert.deepEqual(voiceNote(off('unsupported')), { message: 'unsupported', action: null })
    assert.deepEqual(voiceNote(off('ok')), { message: 'unsupported', action: null })
  })
})

describe('hintView', () => {
  it('offers Open settings only for permission_denied', () => {
    assert.deepEqual(hintView('permission_denied'), { key: 'voice.errors.permission_denied', error: true, openSettings: true })
    for (const code of ['unavailable', 'no_match', 'timeout', 'busy', 'stopped', 'failed'] as const) {
      assert.deepEqual(hintView(code), { key: `voice.errors.${code}`, error: true, openSettings: false })
    }
  })

  it('maps timerFailed and downloading to their own keys', () => {
    assert.deepEqual(hintView('timerFailed'), { key: 'timers.failed', error: true, openSettings: false })
    assert.deepEqual(hintView('downloading'), { key: 'voice.downloading', error: false, openSettings: false })
  })
})

function fakePage() {
  let visible = true
  const visibility = new Set<() => void>()
  const resumed = new Set<() => void>()
  const page = {
    isVisible: () => visible,
    subscribeVisibility: (listener: () => void) => { visibility.add(listener); return () => { visibility.delete(listener) } },
    onResumed: (listener: () => void) => { resumed.add(listener); return () => { resumed.delete(listener) } },
  }
  const setVisible = (next: boolean) => {
    visible = next
    for (const listener of [...visibility]) listener()
  }
  const resume = () => { for (const listener of [...resumed]) listener() }
  return { page, setVisible, resume, listeners: () => visibility.size + resumed.size }
}

describe('watchStatus', () => {
  it('checks now, on visible and on appResumed, never on hidden', () => {
    const { page, setVisible, resume } = fakePage()
    let checks = 0
    const unwatch = watchStatus(page, () => { checks += 1 })
    assert.equal(checks, 1)
    setVisible(false)
    assert.equal(checks, 1)
    setVisible(true)
    assert.equal(checks, 2)
    resume()
    assert.equal(checks, 3)
    unwatch()
    resume()
    setVisible(true)
    assert.equal(checks, 3)
  })

  it('with the machine, a resume re-checks and only the newest status reply applies', async () => {
    const { page, resume } = fakePage()
    const { machine, voice, seen } = setup()
    const unwatch = watchStatus(page, () => machine.checkStatus('en'))
    resume()
    assert.equal(voice.statuses.length, 2)
    const fresh = { ...STATUS, permission: 'denied' as const, listen: false, listenReason: 'permission' as const }
    voice.statuses[1].reply.resolve(fresh)
    voice.statuses[0].reply.resolve(STATUS)
    await flush()
    assert.deepEqual(seen.statuses, [fresh])
    // Leaving the page drops a reply still in flight.
    resume()
    machine.cancelStatus()
    unwatch()
    voice.statuses[2].reply.resolve(STATUS)
    await flush()
    assert.deepEqual(seen.statuses, [fresh])
  })
})

describe('watchHidden', () => {
  it('a hidden page halts the machine: stop is sent and the turn dropped', async () => {
    const { page, setVisible, listeners } = fakePage()
    const { machine, voice, seen } = setup()
    const off = watchHidden(page, machine.halt)
    const reading = machine.speak('Step', true)
    setVisible(true)
    assert.deepEqual(voice.calls, ['speak:Step'])
    setVisible(false)
    assert.deepEqual(voice.calls, ['speak:Step', 'stop'])
    assert.equal(seen.states.at(-1), 'idle')
    voice.speaks[0].reply.resolve({ interrupted: true })
    await reading
    assert.equal(voice.listens.length, 0)
    off()
    assert.equal(listeners(), 0)
  })
})
