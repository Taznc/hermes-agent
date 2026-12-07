/**
 * Fork contract for the one-click approval scope buttons
 * (src/fork/approval-scope-buttons.tsx, anchor `approval-scope-buttons` in
 * components/assistant-ui/tool/approval.tsx).
 *
 * Runs with fork UI on (fork-test seam). Every case renders the real
 * PendingApprovalStack, so removing either anchor site turns this file red:
 * without the JSX site the inline buttons are gone, and without the
 * `hasMoreOptions` site upstream's options dropdown comes back.
 */

import { AssistantRuntimeProvider, type ThreadMessage, useExternalStoreRuntime } from '@assistant-ui/react'
import { cleanup, fireEvent, render as renderUi, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import { PendingApprovalStack } from '@/components/assistant-ui/tool/approval'
import type { HermesGateway } from '@/hermes'
import { releaseApprovalKey } from '@/lib/keybinds/approval-keys'
import { $gateway } from '@/store/gateway'
import { clearAllPrompts, setApprovalRequest } from '@/store/prompts'
import { rememberServerRequest, resetServerRequestsForTests } from '@/store/server-requests'
import { $activeSessionId } from '@/store/session'
import { stubMenuDomApis, stubResizeObserver } from '@/test/jsdom'

import { forkScopeButtonsReplaceMenu } from './approval-scope-buttons'
import { forkUiEnabled, setForkUiEnabled } from './fork-mode'

function Runtime({ children }: { children: ReactNode }) {
  const runtime = useExternalStoreRuntime<ThreadMessage>({ messages: [], isRunning: false, onNew: async () => {} })

  return <AssistantRuntimeProvider runtime={runtime}>{children}</AssistantRuntimeProvider>
}

function render(children: ReactNode) {
  return renderUi(<Runtime>{children}</Runtime>)
}

function setRequest(
  command: string,
  allowPermanent?: boolean,
  extra: { choices?: string[]; requestId?: string; serverRequestId?: string; smartDenied?: boolean } = {}
) {
  $activeSessionId.set('sess-1')
  setApprovalRequest({ allowPermanent, command, description: 'dangerous command', sessionId: 'sess-1', ...extra })
}

/** A live `approval` server request the card answers synchronously. */
function liveApproval(id = 'srq-approval') {
  const respond = vi.fn()
  rememberServerRequest({ fail: vi.fn(), id, method: 'approval', params: {}, respond })

  return respond
}

function mockGateway() {
  const request = vi.fn().mockResolvedValue({ resolved: true })
  $gateway.set({ request } as unknown as HermesGateway)

  return request
}

function renderLiveApproval(allowPermanent?: boolean) {
  const respond = liveApproval()
  mockGateway()
  setRequest('chmod -R 777 /tmp/x', allowPermanent, { requestId: 'apr-1', serverRequestId: 'srq-approval' })
  render(<PendingApprovalStack />)

  return respond
}

beforeAll(() => {
  stubMenuDomApis()
  stubResizeObserver()
})

beforeEach(() => {
  resetServerRequestsForTests()
})

afterEach(() => {
  cleanup()
  releaseApprovalKey()
  clearAllPrompts()
  resetServerRequestsForTests()
  $activeSessionId.set(null)
  $gateway.set(null)
})

describe('fork approval scope buttons', () => {
  it('runs with fork UI on under src/fork/', () => {
    expect(forkUiEnabled()).toBe(true)
    expect(forkScopeButtonsReplaceMenu()).toBe(true)
  })

  it('answers {choice: "session"} from the session button in one click', async () => {
    const respond = renderLiveApproval()

    fireEvent.click(screen.getByRole('button', { name: /Allow this session/ }))

    await waitFor(() => {
      expect(respond).toHaveBeenCalledWith({ choice: 'session' })
    })
    expect(respond).toHaveBeenCalledTimes(1)
  })

  it('answers {choice: "always"} from the always button in one click, with no confirm dialog', async () => {
    const respond = renderLiveApproval()

    fireEvent.click(screen.getByRole('button', { name: /Always allow/ }))

    await waitFor(() => {
      expect(respond).toHaveBeenCalledWith({ choice: 'always' })
    })
    expect(respond).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it("replaces upstream's options dropdown", () => {
    renderLiveApproval()

    expect(screen.getByRole('button', { name: /Allow this session/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Always allow/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /More approval options/ })).toBeNull()
  })

  it('hides "Always allow" when the backend disallows a permanent allow', () => {
    renderLiveApproval(false)

    expect(screen.getByRole('button', { name: /Allow this session/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Always allow/ })).toBeNull()
  })

  it('renders only Run and Reject for a Smart DENY owner override', () => {
    setRequest('rm -rf /', undefined, { smartDenied: true })
    render(<PendingApprovalStack />)

    expect(screen.getByRole('button', { name: /Run/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Reject/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Allow this session/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Always allow/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /More approval options/ })).toBeNull()
  })

  it("falls back to upstream's dropdown when fork UI is off", () => {
    setForkUiEnabled(false)
    renderLiveApproval()

    expect(screen.getByRole('button', { name: /More approval options/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Allow this session/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Always allow/ })).toBeNull()
  })
})
