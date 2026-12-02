import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { FakeBrowser, FakeView, ORIGIN, recorder, sequentialIds, settle } from './spike-fakes.ts'
import { OVERLAY_ID, SpikeLifecycle, eligibleLink, localPath, wireMessage, type LifecycleOptions } from './spike-lifecycle.ts'

function setup(initialPath = '/library', options: LifecycleOptions = {}) {
  const view = new FakeView()
  const { events, emit } = recorder()
  const lifecycle = new SpikeLifecycle(view, emit, { initialPath, newId: sequentialIds('v'), ...options })
  const browser = new FakeBrowser(lifecycle, view, initialPath)
  const named = (event: string) => events.filter((e) => e.event === event)
  return { view, events, lifecycle, browser, named, settle: () => settle(view, browser) }
}

describe('document load', () => {
  it('posts visitStarted before any commit, then rendered and completed once despite Strict Mode', async () => {
    const t = setup()
    assert.deepEqual(t.events.map((e) => e.event), ['visitStarted'])
    assert.equal(t.events[0].action, 'load')
    assert.equal(t.events[0].url, `${ORIGIN}/library`)
    let settled = 0
    t.lifecycle.onFirstSettled(() => settled++)
    await t.settle()
    assert.deepEqual(t.events.map((e) => e.event), ['visitStarted', 'visitRendered', 'visitCompleted'])
    assert.equal(t.events[2].outcome, 'completed')
    assert.equal(t.events[2].routerKey, 'default')
    assert.equal(settled, 1)
    t.lifecycle.onFirstSettled(() => settled++)
    assert.equal(settled, 2, 'a late listener runs at once')
  })

  it('waits for the target content, not the commit', async () => {
    const t = setup()
    t.browser.held.add('/library')
    await t.settle()
    assert.equal(t.named('visitRendered').length, 0)
    t.browser.release('/library')
    await t.settle()
    assert.equal(t.named('visitRendered').length, 1)
  })

  it('takes readiness that arrives before the commit', async () => {
    const t = setup()
    t.lifecycle.routeReady('default')
    t.browser.held.add('/library')
    await t.settle()
    assert.equal(t.named('visitCompleted')[0].outcome, 'completed')
  })

  it('rebinds to where a redirect lands', async () => {
    const t = setup('/nowhere')
    t.browser.held.add('/nowhere')
    t.browser.flush()
    t.browser.navigate('/', true)
    await t.settle()
    const done = t.named('visitCompleted')
    assert.equal(done.length, 1)
    assert.equal(done[0].routerKey, 'k1')
    assert.equal(done[0].action, 'load')
  })

  it('reports a failed first route as failed and still settles', async () => {
    const t = setup('/library/1')
    t.browser.failing.set('/library/1', 500)
    let settled = false
    t.lifecycle.onFirstSettled(() => (settled = true))
    await t.settle()
    assert.equal(t.named('visitRendered').length, 0)
    assert.deepEqual(
      [t.named('visitCompleted')[0].outcome, t.named('visitCompleted')[0].status],
      ['failed', 500],
    )
    assert.equal(settled, true)
  })

  it('times out with status 0 when no content ever reports', async () => {
    const t = setup()
    t.browser.held.add('/library')
    await t.settle()
    t.view.fireTimers()
    const done = t.named('visitCompleted')[0]
    assert.deepEqual([done.outcome, done.status, done.reason], ['failed', 0, 'timeout'])
  })
})

describe('tracked visits', () => {
  it('pushes, gives the new entry the restoration ID, scrolls to the top', async () => {
    const t = setup()
    await t.settle()
    t.view.scroll.top = 300
    const handle = t.lifecycle.start({ location: `${ORIGIN}/library/7`, action: 'advance', restorationId: null, source: 'turbo' })
    assert.equal(t.browser.log.at(-1), 'push /library/7')
    await t.settle()
    const outcome = await handle.outcome
    assert.equal(outcome.kind, 'rendered')
    assert.equal(t.view.scroll.top, 0)
    t.browser.flush()
    assert.equal(t.lifecycle.restorationIdentifier(), handle.restorationId)
  })

  it('replaces without adding an entry', async () => {
    const t = setup()
    await t.settle()
    t.lifecycle.start({ location: '/library?sort=name', action: 'replace', source: 'turbo' })
    await t.settle()
    assert.equal(t.browser.stack.length, 1)
    assert.equal(t.named('visitCompleted').at(-1)?.outcome, 'completed')
  })

  it('never reports a failed route as rendered', async () => {
    const t = setup()
    await t.settle()
    t.browser.failing.set('/library/9', 500)
    const handle = t.lifecycle.start({ location: '/library/9', action: 'advance', source: 'turbo' })
    await t.settle()
    assert.deepEqual(await handle.outcome, { kind: 'failed', status: 500, reason: 'HTTP 500' })
    assert.equal(t.named('visitRendered').length, 1, 'only the document load rendered')
  })

  it('cancels a superseded visit and ignores its late content', async () => {
    const t = setup()
    await t.settle()
    t.browser.held.add('/library/1')
    const first = t.lifecycle.start({ location: '/library/1', action: 'advance', source: 'turbo' })
    await t.settle()
    const second = t.lifecycle.start({ location: '/library/2', action: 'advance', source: 'turbo' })
    t.browser.release('/library/1')
    await t.settle()
    assert.deepEqual(await first.outcome, { kind: 'cancelled', reason: 'superseded' })
    assert.equal((await second.outcome).kind, 'rendered')
    const rendered = t.named('visitRendered').map((e) => e.visitId)
    assert.deepEqual(rendered, ['v1', second.id])
  })

  it('cancels on request and posts the cancellation', async () => {
    const t = setup()
    await t.settle()
    t.browser.held.add('/library/1')
    const handle = t.lifecycle.start({ location: '/library/1', action: 'advance', source: 'turbo' })
    await t.settle()
    handle.cancel('native')
    t.browser.release('/library/1')
    await t.settle()
    assert.deepEqual(await handle.outcome, { kind: 'cancelled', reason: 'native' })
    assert.equal(t.named('visitCompleted').at(-1)?.outcome, 'cancelled')
  })

  it('refuses another origin', async () => {
    const t = setup()
    await t.settle()
    const handle = t.lifecycle.start({ location: 'https://elsewhere.example/', action: 'advance', source: 'turbo' })
    assert.deepEqual(await handle.outcome, { kind: 'failed', status: 0, reason: 'cross-origin' })
  })
})

describe('restore', () => {
  async function libraryThenRecipe() {
    const t = setup()
    await t.settle()
    const libraryRid = t.lifecycle.restorationIdentifier()
    t.view.scroll.top = 420
    const push = t.lifecycle.start({ location: '/library/1', action: 'advance', source: 'turbo' })
    await t.settle()
    t.view.scroll.top = 900
    t.lifecycle.recordScroll()
    return { ...t, libraryRid, recipeRid: push.restorationId }
  }

  it('goes back by the history delta, waits for the expected key, then restores scroll', async () => {
    const t = await libraryThenRecipe()
    const handle = t.lifecycle.start({ location: `${ORIGIN}/library`, action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    assert.equal(t.browser.log.at(-1), 'go -1')
    await t.settle()
    const outcome = await handle.outcome
    assert.equal(outcome.kind, 'rendered')
    assert.equal(outcome.kind === 'rendered' && outcome.restore?.outcome, 'restored')
    assert.equal(t.view.scroll.top, 420)
    assert.equal(t.browser.stack.length, 2, 'no entry was pushed')
    const done = t.named('visitCompleted').at(-1)
    assert.deepEqual((done?.restore as { scroll: unknown } | undefined)?.scroll, {
      expected: { container: 'element', top: 420, left: 0 },
      actual: { container: 'element', top: 420, left: 0 },
    })
  })

  it('restores forward after a cancelled back, as an abandoned iOS swipe does', async () => {
    const t = await libraryThenRecipe()
    t.browser.held.add('/library')
    const back = t.lifecycle.start({ location: '/library', action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    await t.settle()
    back.cancel('swipe-cancelled')
    const forward = t.lifecycle.start({ location: '/library/1', action: 'restore', restorationId: t.recipeRid, source: 'turbo' })
    assert.equal(t.browser.log.at(-1), 'go 1')
    await t.settle()
    assert.deepEqual(await back.outcome, { kind: 'cancelled', reason: 'swipe-cancelled' })
    assert.equal((await forward.outcome).kind, 'rendered')
    assert.equal(t.view.scroll.top, 900)
    assert.equal(t.browser.current.path, '/library/1')
  })

  it('drops forward entries on a second push, so the old ID is missing, not guessed', async () => {
    const t = await libraryThenRecipe()
    t.lifecycle.start({ location: '/library', action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    await t.settle()
    const second = t.lifecycle.start({ location: '/library/2', action: 'advance', source: 'turbo' })
    await t.settle()
    const back = t.lifecycle.start({ location: '/library', action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    await t.settle()
    assert.equal(t.browser.current.path, '/library')
    assert.equal(t.view.scroll.top, 420)
    const stale = t.lifecycle.start({ location: '/library/1', action: 'restore', restorationId: t.recipeRid, source: 'turbo' })
    await t.settle()
    const outcome = await stale.outcome
    assert.equal(outcome.kind === 'rendered' && outcome.restore?.outcome, 'missing-id')
    assert.equal(t.browser.log.at(-1), 'replace /library/1')
    assert.equal(t.browser.stack.length, 2, 'replaced, never pushed')
    assert.notEqual(second.restorationId, back.restorationId)
  })

  it('follows the restored page replacing its own URL, as Library does on mount', async () => {
    const t = await libraryThenRecipe()
    const handle = t.lifecycle.start({ location: '/library', action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    t.browser.flush()
    t.browser.navigate('/library', true)
    t.browser.flush()
    await t.settle()
    const outcome = await handle.outcome
    assert.equal(outcome.kind, 'rendered')
    assert.equal(outcome.kind === 'rendered' && outcome.key, t.browser.current.key)
    assert.equal(t.view.scroll.top, 420)
    assert.equal(t.lifecycle.restorationIdentifier(), t.libraryRid, 'the replaced entry keeps its ID')
    const again = t.lifecycle.start({ location: '/library/1', action: 'restore', restorationId: t.recipeRid, source: 'turbo' })
    await t.settle()
    assert.equal((await again.outcome).kind, 'rendered')
    assert.equal(t.view.scroll.top, 900)
  })

  it('treats a missing or unknown ID as missing and replaces', async () => {
    const t = await libraryThenRecipe()
    for (const restorationId of [null, '', 'unknown']) {
      const handle = t.lifecycle.start({ location: '/library', action: 'restore', restorationId, source: 'turbo' })
      await t.settle()
      const outcome = await handle.outcome
      assert.equal(outcome.kind === 'rendered' && outcome.restore?.outcome, 'missing-id')
      assert.equal(t.browser.stack.length, 2)
    }
  })

  it('treats an ID whose entry shows another path as a mismatch', async () => {
    const t = await libraryThenRecipe()
    const handle = t.lifecycle.start({ location: '/planner', action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    await t.settle()
    const outcome = await handle.outcome
    assert.equal(outcome.kind === 'rendered' && outcome.restore?.outcome, 'path-mismatch')
  })

  it('fails when history lands on another entry than the one expected', async () => {
    const t = await libraryThenRecipe()
    const handle = t.lifecycle.start({ location: '/library', action: 'restore', restorationId: t.libraryRid, source: 'turbo' })
    t.browser.go(-1)
    t.browser.stack.unshift({ key: 'other', idx: 0, path: '/library' })
    t.browser.index = 1
    await t.settle()
    assert.deepEqual(await handle.outcome, { kind: 'failed', status: 0, reason: 'restore-key-mismatch' })
  })

  it('restores scroll on an untracked browser back, ignoring scrolls while the page swaps', async () => {
    const t = await libraryThenRecipe()
    t.browser.held.add('/library')
    t.browser.go(-1)
    t.browser.flush()
    t.view.scroll.top = 5
    t.lifecycle.recordScroll()
    t.browser.release('/library')
    await t.settle()
    const visit = t.named('visitCompleted').at(-1)
    assert.deepEqual([visit?.source, visit?.action, visit?.outcome], ['web', 'restore', 'completed'])
    assert.equal(t.view.scroll.top, 420)
  })

  it('ignores scroll reports while history runs ahead of the commit', async () => {
    const t = await libraryThenRecipe()
    t.browser.go(-1)
    t.browser.stateKey = 'default'
    t.view.scroll.top = 1
    t.lifecycle.recordScroll()
    await t.settle()
    assert.equal(t.view.scroll.top, 420)
    t.browser.go(1)
    await t.settle()
    assert.equal(t.view.scroll.top, 900)
  })
})

describe('P0-11a wire', () => {
  it('sends exactly the P0-11a shapes, and nothing for failed, cancelled or ignored events', async () => {
    const t = setup()
    await t.settle()
    t.browser.failing.set('/library/9', 500)
    t.lifecycle.start({ location: '/library/9', action: 'advance', source: 'turbo' })
    await t.settle()
    t.browser.held.add('/library/2')
    t.lifecycle.start({ location: '/library/2', action: 'advance', source: 'turbo' }).cancel()
    t.lifecycle.followLink(new URL('/planner', ORIGIN))
    t.lifecycle.setOverlay(true)
    t.lifecycle.handleBack()
    t.lifecycle.handleBack()
    t.lifecycle.propose(new URL('/shopping?list=2#top', ORIGIN), 'par')
    t.lifecycle.propose(new URL('/planner', ORIGIN), 'turbo')
    const wire = t.events.map(({ event, ...data }) => wireMessage(event as never, data)).filter((m) => m !== null)
    assert.deepEqual(wire, [
      { event: 'visitStarted', data: { path: '/library' } },
      { event: 'visitRendered', data: { path: '/library' } },
      { event: 'visitCompleted', data: { path: '/library' } },
      { event: 'visitStarted', data: { path: '/library/9' } },
      { event: 'visitStarted', data: { path: '/library/2' } },
      { event: 'overlayState', data: { open: true } },
      { event: 'overlayState', data: { open: false } },
      { event: 'visitProposed', data: { path: '/shopping?list=2#top', action: 'advance' } },
    ])
  })

  it('runs a native navigate in place and rejects what P0-11a rejects', async () => {
    const t = setup()
    await t.settle()
    assert.equal(t.lifecycle.handleNavigate({ path: '/planner' }), true)
    await t.settle()
    assert.equal(t.lifecycle.handleNavigate({ path: '/library?x=1', action: 'replace' }), true)
    await t.settle()
    assert.deepEqual(t.browser.log, ['push /planner', 'replace /library?x=1'])
    assert.equal(t.named('visitCompleted').at(-1)?.source, 'native')
    assert.equal(t.named('visitProposed').length, 0, 'never proposed back')
    for (const bad of [{ path: '//evil.example' }, { path: '/api/me' }, { path: 'library' }, { path: '/x', action: 'restore' }, null, 'x']) {
      assert.equal(t.lifecycle.handleNavigate(bad), false)
    }
  })

  it('validates paths like P0-11a localPath', () => {
    assert.equal(localPath('/library/1?servings=2#steps', ORIGIN), '/library/1?servings=2#steps')
    assert.equal(localPath('/a/../planner', ORIGIN), '/planner')
    for (const bad of ['//host', '/..//host', '/%61pi/me', '/auth/app-session', '/logout', '/a\\b', '/a b', 'http://localhost:5006/', 7]) {
      assert.equal(localPath(bad, ORIGIN), null, String(bad))
    }
  })

  it('treats a page replacing its own URL as the same visit, keeping its ID', async () => {
    const t = setup()
    await t.settle()
    const rid = t.lifecycle.restorationIdentifier()
    const started = t.named('visitStarted').length
    t.browser.navigate('/library', true)
    await t.settle()
    assert.equal(t.named('visitStarted').length, started)
    assert.equal(t.lifecycle.restorationIdentifier(), rid)
  })
})

describe('overlay and native back', () => {
  it('closes an open overlay on back and posts each state once', async () => {
    const t = setup()
    let changes = 0
    t.lifecycle.subscribeOverlay(() => changes++)
    t.lifecycle.setOverlay(true)
    t.lifecycle.setOverlay(true)
    assert.equal(t.lifecycle.handleBack(), true)
    assert.equal(t.lifecycle.overlay, false)
    assert.equal(t.lifecycle.handleBack(), false)
    assert.deepEqual(
      t.named('overlayState').map((e) => [e.open, e.reason, e.id]),
      [
        [true, 'web', OVERLAY_ID],
        [false, 'back', OVERLAY_ID],
        [false, 'back-ignored', OVERLAY_ID],
      ],
    )
    assert.equal(changes, 2)
  })
})

describe('links', () => {
  const anchor = (href: string, attributes: Record<string, string> = {}, optedOut = false) => ({
    href: new URL(href, ORIGIN).href,
    getAttribute: (name: string) => attributes[name] ?? null,
    hasAttribute: (name: string) => name in attributes,
    closest: (selector: string) => (selector === '[data-turbo="false"]' && optedOut ? {} : null),
  })
  const click = (link: unknown, extra: Record<string, unknown> = {}) => ({
    defaultPrevented: false,
    button: 0,
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    altKey: false,
    target: { closest: () => link },
    ...extra,
  })

  it('takes plain same-origin SPA links only', () => {
    assert.equal(eligibleLink(click(anchor('/library/1')), ORIGIN)?.pathname, '/library/1')
    assert.equal(eligibleLink(click(anchor('https://elsewhere.example/x')), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/api/me')), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/logout')), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/library/1', { target: '_blank' })), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/library/1', { download: '' })), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/library/1'), { metaKey: true }), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/library/1'), { defaultPrevented: true }), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/library/1'), { button: 1 }), ORIGIN), null)
    assert.equal(eligibleLink(click(anchor('/library/1'), {}), ORIGIN)?.origin, ORIGIN)
    assert.equal(eligibleLink(click(anchor('/library/1', {}, true)), ORIGIN), null)
    assert.equal(eligibleLink(click(null), ORIGIN), null)
  })

  it('proposes to native B only with a transport, and leaves same-page anchors to the page', async () => {
    let native = false
    const t = setup('/library', { nativeAvailable: () => native })
    await t.settle()
    assert.equal(t.lifecycle.followLink(new URL('/library/1', ORIGIN)), false)
    native = true
    assert.equal(t.lifecycle.followLink(new URL('/library#top', ORIGIN)), false)
    assert.equal(t.lifecycle.followLink(new URL('/library/1', ORIGIN)), true)
    assert.deepEqual(
      t.named('visitProposed').map((e) => [e.path, e.navigator, e.action]),
      [['/library/1', 'par', 'advance']],
    )
    const taken: string[] = []
    t.lifecycle.setProposer((url) => taken.push(url.pathname))
    assert.equal(t.lifecycle.followLink(new URL('/library#top', ORIGIN)), true)
    assert.deepEqual(taken, ['/library'])
  })
})
