// Fork (D5): the src/fork/transcript-copy seams that the moved tests
// (user-message-copy, transcript-copy-message, double-click-selection,
// user-bubble-right-click) do not already pin.
import { AssistantRuntimeProvider, type ThreadMessage, useExternalStoreRuntime } from '@assistant-ui/react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppContextMenu } from '@/app/context-menu/app-context-menu'
import { $contextMenu } from '@/app/context-menu/store'
import { resolveDomTarget } from '@/app/context-menu/target'
import { stubThreadEnvironment, userMessage } from '@/components/assistant-ui/test-utils'
import { Thread } from '@/components/assistant-ui/thread'
import { setForkUiEnabled } from '@/fork/fork-mode'
import type { Translations } from '@/i18n'
import { $displayTimestamps } from '@/store/display-timestamps'
import { $reactionsEnabled } from '@/store/reactions-enabled'

import { forkMessageCopy, type MenuItem } from './menu-copy'
import { messageTextAt } from './message-text'
import { stopMultiClick } from './selection-click'

stubThreadEnvironment()

const STAMP = new Date('2026-05-01T00:00:00.000Z')
const desktopWindow = window as unknown as { hermesDesktop?: Window['hermesDesktop'] }
let writeClipboard: ReturnType<typeof vi.fn>

function systemMessage(text: string): ThreadMessage {
  return {
    id: 'system-1',
    role: 'system',
    content: [{ type: 'text', text }],
    createdAt: STAMP,
    metadata: { custom: { timelineTimestamp: STAMP.getTime() / 1000 } }
  } as unknown as ThreadMessage
}

function Transcript({ messages }: { messages: ThreadMessage[] }) {
  const runtime = useExternalStoreRuntime<ThreadMessage>({ messages, isRunning: false, onNew: async () => {} })

  return (
    <MemoryRouter>
      <AppContextMenu />
      <AssistantRuntimeProvider runtime={runtime}>
        <Thread />
      </AssistantRuntimeProvider>
    </MemoryRouter>
  )
}

function attach(html: string): HTMLElement {
  const host = document.createElement('div')

  host.innerHTML = html
  document.body.appendChild(host)

  return host
}

beforeEach(() => {
  writeClipboard = vi.fn().mockResolvedValue(true)
  desktopWindow.hermesDesktop = { writeClipboard } as unknown as Window['hermesDesktop']
})

afterEach(() => {
  cleanup()
  $contextMenu.set(null)
  $displayTimestamps.set(false)
  $reactionsEnabled.set(false)
  delete desktopWindow.hermesDesktop
  document.body.innerHTML = ''
})

describe('Copy message on an upstream system row', () => {
  it('copies the row without its timestamp (chrome stripped by selector, no stamp)', async () => {
    $displayTimestamps.set(true)
    const { container } = render(<Transcript messages={[systemMessage('model switched to x')]} />)

    const row = container.querySelector<HTMLElement>('[data-slot="aui_system-message-root"]')!
    const stamp = row.querySelector('[data-slot="timeline-timestamp"]')?.textContent

    // The rendered row really carries the timestamp, and upstream stamps nothing.
    expect(stamp).toBeTruthy()
    expect(row.textContent).toContain(stamp!)
    expect(row.hasAttribute('data-message-copy-text')).toBe(false)

    fireEvent.contextMenu(row)
    fireEvent.click(await screen.findByText('Copy message'))

    await waitFor(() => expect(writeClipboard).toHaveBeenCalledTimes(1))
    expect(writeClipboard.mock.calls[0]?.[0]).toBe('model switched to x')
  })
})

describe('messageTextAt', () => {
  it('strips the reaction badge and checkpoint controls a root renders', () => {
    const host = attach(
      '<div data-slot="aui_user-message-root"><p>the prompt</p>' +
        '<div data-slot="aui_msg-reactions">🎉</div><time data-slot="timeline-timestamp">9:41</time>' +
        '<div class="checkpoint-container">Restore checkpoint 1/2</div></div>'
    )

    expect(messageTextAt(host.querySelector('p'))).toBe('the prompt')
  })

  it('prefers the copy text a descendant of the root stamps', () => {
    const host = attach(
      '<div data-slot="aui_user-message-root"><div data-message-copy-text="prompt\n@file:`a.md`">' +
        '<span>prompt</span></div><time data-slot="timeline-timestamp">9:41</time></div>'
    )

    expect(messageTextAt(host.querySelector('time'))).toBe('prompt\n@file:`a.md`')
  })
})

describe('fork UI off (upstream tests)', () => {
  it('adds no messageText to the resolved target, so the menu offers no Copy message', () => {
    setForkUiEnabled(false)
    const host = attach('<div data-slot="aui_assistant-message-content"><p>reply</p></div>')

    expect(resolveDomTarget(host.querySelector('p'))).not.toHaveProperty('messageText')
  })

  it('keeps upstream user bubble: skip marker always on, no copy stamp, no picker Copy', async () => {
    setForkUiEnabled(false)
    const view = render(<Transcript messages={[userMessage('user-1', 'plain prompt')]} />)

    const text = await screen.findByText('plain prompt')
    const host = text.closest('[data-context-menu-skip]')

    // Upstream stamps the marker even with reactions off.
    expect(host).toBeTruthy()
    expect(host!.hasAttribute('data-message-copy-text')).toBe(false)
    view.unmount()

    $reactionsEnabled.set(true)
    render(<Transcript messages={[userMessage('user-1', 'plain prompt')]} />)
    fireEvent.contextMenu(await screen.findByText('plain prompt'))
    expect(await screen.findByRole('button', { name: '👍' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Copy message' })).toBeNull()
  })
})

describe('forkMessageCopy (app menu sections)', () => {
  const t = { assistant: { thread: {} } } as unknown as Translations
  const Item: MenuItem = ({ label }) => <span>{label}</span>
  const selectionGroup = () => [[<span key="selection-copy">Copy</span>]]
  const keys = (sections: ReactNode[][]) => sections.map(group => group.map(node => (node as { key: string }).key))

  it('joins the selection Copy group, so the two copies sit together', () => {
    const sections = selectionGroup()

    forkMessageCopy(sections, { editable: null, messageText: 'reply' }, t, Item)

    expect(keys(sections)).toEqual([['selection-copy', 'message-copy']])
  })

  it('stands alone without a selection, and is absent in an editable or outside a message', () => {
    const alone: ReactNode[][] = []
    const editable = selectionGroup()
    const outside = selectionGroup()

    forkMessageCopy(alone, { editable: null, messageText: 'reply' }, t, Item)
    forkMessageCopy(editable, { editable: document.createElement('textarea'), messageText: 'reply' }, t, Item)
    forkMessageCopy(outside, { editable: null, messageText: '' }, t, Item)

    expect(keys(alone)).toEqual([['message-copy']])
    expect(keys(editable)).toEqual([['selection-copy']])
    expect(keys(outside)).toEqual([['selection-copy']])
  })
})

describe('stopMultiClick (watch-window bubble)', () => {
  function Harness({ children, onOuter }: { children: ReactNode; onOuter: () => void }) {
    return <div onClick={onOuter}>{children}</div>
  }

  it.each([
    [1, 1],
    [2, 0],
    [3, 0]
  ])('click detail=%i reaches the button’s own onClick %i time(s)', (detail, calls) => {
    const onClick = vi.fn()
    const onOuter = vi.fn()

    render(
      <Harness onOuter={onOuter}>
        <button onClick={onClick} onClickCapture={stopMultiClick} type="button">
          bubble
        </button>
      </Harness>
    )

    fireEvent.click(screen.getByText('bubble'), { detail })

    expect(onClick).toHaveBeenCalledTimes(calls)
    expect(onOuter).toHaveBeenCalledTimes(calls)
  })
})
