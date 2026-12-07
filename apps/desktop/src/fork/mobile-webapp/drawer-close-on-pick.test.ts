// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { PANE_TOGGLE_REVEAL_EVENT } from '@/components/pane-shell'

import { installDrawerCloseOnPick } from './drawer-close-on-pick'

function mountDrawer() {
  document.body.innerHTML = `
    <div data-narrow-overlay="chat-sidebar">
      <button data-slot="row-button" id="session">hello sidebar</button>
      <button id="caret">Sessions</button>
      <button id="nav">Capabilities</button>
    </div>
    <button data-slot="row-button" id="outside">elsewhere</button>`
}

const flush = () => new Promise(resolve => setTimeout(resolve, 5))

describe('drawer closes after a pick (iOS bug 4)', () => {
  let uninstall = () => {}
  const closes = vi.fn()
  const listener = (event: Event) => closes((event as CustomEvent).detail)

  afterEach(() => {
    uninstall()
    window.removeEventListener(PANE_TOGGLE_REVEAL_EVENT, listener)
    closes.mockReset()
    window.location.hash = ''
    document.body.innerHTML = ''
  })

  it('closes the revealed drawer when a session row is picked', async () => {
    mountDrawer()
    window.addEventListener(PANE_TOGGLE_REVEAL_EVENT, listener)
    uninstall = installDrawerCloseOnPick(document)

    document.getElementById('session')!.click()
    await flush()

    expect(closes).toHaveBeenCalledWith({ id: 'chat-sidebar', mode: 'close' })
  })

  it('closes when a tap in the drawer navigates', async () => {
    mountDrawer()
    window.addEventListener(PANE_TOGGLE_REVEAL_EVENT, listener)
    uninstall = installDrawerCloseOnPick(document)
    document.getElementById('nav')!.addEventListener('click', () => {
      window.location.hash = '#/capabilities'
    })

    document.getElementById('nav')!.click()
    await flush()

    expect(closes).toHaveBeenCalledTimes(1)
  })

  it('keeps the drawer for taps that neither pick nor navigate, and ignores taps outside it', async () => {
    mountDrawer()
    window.addEventListener(PANE_TOGGLE_REVEAL_EVENT, listener)
    uninstall = installDrawerCloseOnPick(document)

    document.getElementById('caret')!.click()
    document.getElementById('outside')!.click()
    await flush()

    expect(closes).not.toHaveBeenCalled()
  })
})
