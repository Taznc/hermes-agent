// Anchor `transcript-document` (thread/assistant-message.tsx): in the fork a
// double-click in the transcript selects text, as in any document, so
// upstream's double-click heart is off (decision D5). The reaction picker
// still offers the heart. Upstream's gesture test,
// thread/double-click-reaction.test.tsx, runs with fork UI off.
import { AssistantRuntimeProvider, type ThreadMessage, useExternalStoreRuntime } from '@assistant-ui/react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { assistantMessage, stubThreadEnvironment } from '@/components/assistant-ui/test-utils'
import { Thread } from '@/components/assistant-ui/thread'
import type * as ReactionsStore from '@/store/reactions'
import { $reactionsEnabled } from '@/store/reactions-enabled'
import { $localReactions } from '@/store/reactions-local'

import { forkUiEnabled, setForkUiEnabled } from './fork-mode'
import { forkTapback } from './transcript-document'

stubThreadEnvironment()

vi.mock('@/store/reactions', async importOriginal => ({
  ...(await importOriginal<typeof ReactionsStore>()),
  toggleMessageReaction: vi.fn(async () => {})
}))

function Harness() {
  const runtime = useExternalStoreRuntime<ThreadMessage>({
    messages: [assistantMessage()],
    isRunning: false,
    onNew: async () => {}
  })

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <Thread />
    </AssistantRuntimeProvider>
  )
}

async function doubleClickReply() {
  const text = await screen.findByText('done')
  const range = document.createRange()

  // A real double-click has already selected the word when the handler runs.
  range.selectNodeContents(text)
  window.getSelection()!.addRange(range)
  fireEvent.doubleClick(text.closest('[data-slot="aui_assistant-message-root"]')!, { detail: 2 })
}

beforeEach(() => {
  $localReactions.set({})
  $reactionsEnabled.set(true)
})

afterEach(() => {
  cleanup()
  window.getSelection()?.removeAllRanges()
  $reactionsEnabled.set(false)
})

describe('transcript-document: no double-click heart', () => {
  it('runs with fork UI on in src/fork', () => {
    expect(forkUiEnabled()).toBe(true)
  })

  it('drops the handler only while fork UI is on', () => {
    const handler = () => {}

    expect(forkTapback(handler)).toBeUndefined()
    setForkUiEnabled(false)
    expect(forkTapback(handler)).toBe(handler)
  })

  it('leaves the selection and adds no reaction when a reply is double-clicked', async () => {
    render(<Harness />)
    await doubleClickReply()

    expect(window.getSelection()!.toString()).toBe('done')
    expect($localReactions.get()['assistant-1']).toBeUndefined()
  })

  it('is what turns the gesture off: with fork UI off the same double-click hearts the reply', async () => {
    setForkUiEnabled(false)
    render(<Harness />)
    await doubleClickReply()

    await waitFor(() => expect($localReactions.get()['assistant-1']?.[0]?.emoji).toBe('❤️'))
    expect(window.getSelection()!.toString()).toBe('')
  })
})
