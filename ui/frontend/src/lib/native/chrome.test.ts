import assert from 'node:assert/strict'
import { afterEach, describe, it, mock } from 'node:test'

import { receive, setAdapter, type BridgeEnvelope } from './bridge.ts'
import { USER_CHOICE_TIMEOUT_MS, hasNativeChrome, nativeConfirm, nativeMenu, nativeSelect, reportTheme } from './chrome.ts'

const BRIDGE_2 = 'X PickARecipeApp/9 (android; bridge 2)'
const BRIDGE_1 = 'X PickARecipeApp/9 (android; bridge 1)'
const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
const CONFIRM = { title: 'Delete recipe?', confirmLabel: 'Delete', cancelLabel: 'Cancel', destructive: true }

type Respond = (message: BridgeEnvelope) => Record<string, unknown> | undefined

function stubShell({ ua = BRIDGE_2, components, respond = () => undefined }: { ua?: string; components?: string[]; respond?: Respond } = {}) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent: ua }, configurable: true, writable: true })
  const win: Record<string, unknown> = { location: { href: 'https://recipes.example/recipe/7' } }
  win.top = win
  globals.window = win
  const sent: BridgeEnvelope[] = []
  setAdapter({
    supportedComponents: components,
    isAvailable: () => true,
    send(message) {
      sent.push(message)
      const data = respond(message)
      if (data) queueMicrotask(() => receive({ id: message.id, component: message.component, event: message.event, data }))
    },
  })
  return sent
}

const withoutMetadata = (message: BridgeEnvelope) => {
  const { metadata: _, ...data } = message.data
  return data
}

afterEach(() => {
  setAdapter(null)
  mock.timers.reset()
  delete globals.window
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('capability', () => {
  it('needs an app at bridge 2 or later that has not left the component out', () => {
    stubShell({ ua: 'Mozilla/5.0' })
    assert.equal(hasNativeChrome('alert'), false)
    stubShell({ ua: BRIDGE_1 })
    assert.equal(hasNativeChrome('alert'), false)
    stubShell({ ua: BRIDGE_1, components: ['alert', 'menu', 'select'] })
    assert.equal(hasNativeChrome('menu'), false)
    stubShell()
    assert.deepEqual(['alert', 'menu', 'select'].map((c) => hasNativeChrome(c as 'alert')), [true, true, true])
    stubShell({ components: ['alert'] })
    assert.deepEqual(['alert', 'menu', 'select'].map((c) => hasNativeChrome(c as 'alert')), [true, false, false])
  })

  it('leaves the web dialog to the caller without sending anything below bridge 2', async () => {
    const sent = stubShell({ ua: BRIDGE_1, respond: () => ({ confirmed: true }) })
    assert.equal(await nativeConfirm(CONFIRM), undefined)
    assert.equal(await nativeMenu([{ label: 'Edit' }]), undefined)
    assert.equal(await nativeSelect([{ value: 'a', label: 'A' }]), undefined)
    reportTheme('dark')
    assert.equal(sent.length, 0)
  })
})

describe('nativeConfirm', () => {
  it('sends the texts and resolves true only on an explicit confirmation', async () => {
    let answer: Record<string, unknown> = { confirmed: true }
    const sent = stubShell({ respond: () => answer })
    assert.equal(await nativeConfirm({ ...CONFIRM, message: 'It cannot be undone.' }), true)
    assert.deepEqual(withoutMetadata(sent[0]), { ...CONFIRM, message: 'It cannot be undone.' })
    assert.equal(await nativeConfirm({ ...CONFIRM, message: '' }), true)
    assert.equal('message' in sent[1].data, false)
    for (answer of [{ confirmed: false }, { confirmed: 'yes' }, { ok: true }]) assert.equal(await nativeConfirm(CONFIRM), false)
  })

  it('waits ten minutes for the user, then counts the dialog as dismissed and ignores a late reply', async () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    const sent = stubShell()
    const pending = nativeConfirm(CONFIRM)
    mock.timers.tick(USER_CHOICE_TIMEOUT_MS - 1)
    let settled = false
    void pending.then(() => (settled = true))
    await Promise.resolve()
    assert.equal(settled, false)
    mock.timers.tick(1)
    assert.equal(await pending, false)
    receive({ id: sent[0].id, component: 'alert', event: 'confirm', data: { confirmed: true } })
  })

  it('falls back to the web dialog when the message cannot be posted', async () => {
    stubShell()
    setAdapter({
      isAvailable: () => true,
      send() {
        throw new Error('handler gone')
      },
    })
    assert.equal(await nativeConfirm(CONFIRM), undefined)
  })
})

describe('nativeMenu', () => {
  const edit = { label: 'Edit' }
  const remove = { label: 'Delete', destructive: true }
  const share = { label: 'Share', disabled: true }
  const units = { label: 'Units', items: [{ label: 'Metric', checked: true }, { label: 'US', checked: false }] }

  it('flattens entries into sections with index ids and returns the chosen entry', async () => {
    const sent = stubShell({ respond: () => ({ id: '5' }) })
    assert.equal(await nativeMenu(['separator', edit, 'separator', 'separator', share, remove], 'Recipe'), remove)
    assert.deepEqual(withoutMetadata(sent[0]), {
      title: 'Recipe',
      items: [
        { id: '1', label: 'Edit', section: 0 },
        { id: '4', label: 'Share', section: 1, disabled: true },
        { id: '5', label: 'Delete', section: 1, destructive: true },
      ],
    })
  })

  it('returns null for a dismissal, an unknown id or a disabled item', async () => {
    for (const data of [{ id: null }, { id: '9' }, { id: 1 }, { id: '1' }, {}]) {
      stubShell({ respond: () => data })
      assert.equal(await nativeMenu([edit, share]), null, JSON.stringify(data))
    }
  })

  it('posts nothing when no entry is left to choose, and counts it as dismissed', async () => {
    const sent = stubShell({ respond: () => ({ id: '0' }) })
    assert.equal(await nativeMenu([]), null)
    assert.equal(await nativeMenu(['separator', 'separator']), null)
    assert.deepEqual(sent, [])
  })

  it('opens a submenu as a second menu titled with its label', async () => {
    const sent = stubShell({ respond: () => ({ id: '1' }) })
    assert.deepEqual(await nativeMenu([edit, units]), units.items[1])
    assert.deepEqual(sent[0].data.items, [{ id: '0', label: 'Edit', section: 0 }, { id: '1', label: 'Units', section: 0, submenu: true }])
    assert.deepEqual(withoutMetadata(sent[1]), {
      title: 'Units',
      items: [{ id: '0', label: 'Metric', section: 0, checked: true }, { id: '1', label: 'US', section: 0, checked: false }],
    })
  })

  it('counts a submenu that cannot be posted as dismissed, never as the web menu', async () => {
    const sent: BridgeEnvelope[] = []
    stubShell()
    setAdapter({
      isAvailable: () => true,
      send(message) {
        if (sent.push(message) > 1) throw new Error('handler gone')
        queueMicrotask(() => receive({ id: message.id, component: 'menu', event: 'show', data: { id: '0' } }))
      },
    })
    assert.equal(await nativeMenu([units]), null)
  })
})

describe('nativeSelect', () => {
  const options = [{ value: 'metric', label: 'Metric' }, { value: 'us', label: 'US', disabled: true }, { value: 'original', label: 'Original' }]

  it('sends the options and current value and returns a valid choice', async () => {
    const sent = stubShell({ respond: () => ({ value: 'original' }) })
    assert.equal(await nativeSelect(options, 'metric', 'Units'), 'original')
    assert.deepEqual(withoutMetadata(sent[0]), {
      options: [{ value: 'metric', label: 'Metric' }, { value: 'us', label: 'US', disabled: true }, { value: 'original', label: 'Original' }],
      value: 'metric',
      title: 'Units',
    })
    assert.equal(await nativeSelect(options), 'original')
    assert.deepEqual(Object.keys(sent[1].data), ['options', 'metadata'])
  })

  it('posts nothing for an empty picker, and counts it as dismissed', async () => {
    const sent = stubShell({ respond: () => ({ value: 'metric' }) })
    assert.equal(await nativeSelect([], 'metric', 'Lists'), null)
    assert.deepEqual(sent, [])
  })

  it('returns null for a dismissal, a disabled or unknown value, and a timeout', async () => {
    for (const data of [{ value: null }, { value: 'us' }, { value: 'imperial' }]) {
      stubShell({ respond: () => data })
      assert.equal(await nativeSelect(options, 'metric'), null)
    }
    mock.timers.enable({ apis: ['setTimeout'] })
    stubShell()
    const pending = nativeSelect(options)
    mock.timers.tick(USER_CHOICE_TIMEOUT_MS)
    assert.equal(await pending, null)
  })
})

describe('reportTheme', () => {
  it('posts the appearance to an app with the theme component', () => {
    const sent = stubShell()
    reportTheme('light')
    assert.deepEqual([sent[0].component, sent[0].event, withoutMetadata(sent[0])], ['theme', 'set', { appearance: 'light' }])
    const none = stubShell({ components: ['alert'] })
    reportTheme('dark')
    assert.equal(none.length, 0)
  })
})
