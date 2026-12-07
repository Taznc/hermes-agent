// Fork: Copy message in the app context menu (moved from
// app/context-menu/app-context-menu.test.tsx, whose upstream file is restored).
// A right-click inside a chat message resolves the whole message, so the menu
// can copy it; chrome outside any message offers no Copy message.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppContextMenu } from '@/app/context-menu/app-context-menu'
import { $contextMenu } from '@/app/context-menu/store'
import { resolveDomTarget } from '@/app/context-menu/target'
import { closeRightRail } from '@/store/preview'
import { $connection } from '@/store/session'

const desktopWindow = window as unknown as { hermesDesktop?: Window['hermesDesktop'] }

function installBridge(partial: Partial<Window['hermesDesktop']> = {}) {
  desktopWindow.hermesDesktop = {
    openExternal: vi.fn().mockResolvedValue(undefined),
    writeClipboard: vi.fn().mockResolvedValue(true),
    ...partial
  } as unknown as Window['hermesDesktop']
}

function mountMenu() {
  return render(
    <MemoryRouter>
      <AppContextMenu />
    </MemoryRouter>
  )
}

function attach(html: string): HTMLElement {
  const host = document.createElement('div')

  host.innerHTML = html
  document.body.appendChild(host)

  return host
}

afterEach(() => {
  $contextMenu.set(null)
  $connection.set(null)
  closeRightRail()
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
  delete desktopWindow.hermesDesktop
})

describe('resolveDomTarget: chat message text', () => {
  // `messageText` is the fork's field (src/fork/transcript-copy/message-text.ts),
  // spread into upstream's target, so upstream's type does not declare it.
  const messageTarget = (element: Element | null) =>
    resolveDomTarget(element) as ReturnType<typeof resolveDomTarget> & { messageText?: string }

  it('resolves the enclosing chat message so the menu can copy it whole', () => {
    const host = attach(
      '<div data-slot="aui_assistant-message-content"><p>first line</p><p>second line</p></div>' +
        '<div data-slot="aui_user-message-root"><span>my prompt</span></div>' +
        '<p>loose text outside any message</p>'
    )

    const inAssistant = messageTarget(host.querySelector('[data-slot="aui_assistant-message-content"] p'))
    const inUser = messageTarget(host.querySelector('[data-slot="aui_user-message-root"] span'))
    const outside = messageTarget(host.querySelector('div + div + p'))

    // The whole message, from a click on one line inside it.
    expect(inAssistant.messageText).toContain('first line')
    expect(inAssistant.messageText).toContain('second line')
    expect(inUser.messageText).toBe('my prompt')
    // Text that is not a chat message offers no Copy message.
    expect(outside.messageText).toBe('')
  })

  it('prefers the text a message root stamps over its rendered chrome', () => {
    const host = attach(
      '<div data-slot="aui_user-message-root" data-message-copy-text="  just the prompt  ">' +
        '<span>just the prompt</span><span>🎉</span><time>9:41 AM</time></div>'
    )

    expect(messageTarget(host.querySelector('span')).messageText).toBe('just the prompt')
  })
})

describe('AppContextMenu: Copy message', () => {
  it('offers Copy message on a chat message right-click and copies the whole message', async () => {
    const writeClipboard = vi.fn().mockResolvedValue(true)

    installBridge({ writeClipboard })
    mountMenu()
    const host = attach('<div data-slot="aui_assistant-message-content"><p>whole</p><p>reply</p></div>')

    fireEvent.contextMenu(host.querySelector('p')!)
    fireEvent.click(await screen.findByText('Copy message'))

    await waitFor(() => expect(writeClipboard).toHaveBeenCalled())
    expect(String(writeClipboard.mock.calls[0]?.[0])).toContain('whole')
    expect(String(writeClipboard.mock.calls[0]?.[0])).toContain('reply')
  })

  it('does not offer Copy message on chrome outside any message', async () => {
    installBridge()
    mountMenu()
    const host = attach('<div><p>plain chrome</p></div>')

    fireEvent.contextMenu(host.querySelector('p')!)

    expect(await screen.findByText('Settings')).toBeTruthy()
    expect(screen.queryByText('Copy message')).toBeNull()
  })
})
