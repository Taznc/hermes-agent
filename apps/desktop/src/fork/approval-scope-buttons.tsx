/**
 * One-click approval scope buttons (fork feature from 17b5b746022, extracted to
 * src/fork by t_971e4fcf).
 *
 * Upstream's command approval card offers "Allow this session" and "Always
 * allow" from an options dropdown, and "Always allow" goes through a confirm
 * dialog. The fork shows both as inline buttons that answer in one click, each
 * only when the backend offers that scope.
 *
 * Wired into components/assistant-ui/tool/approval.tsx by the
 * `approval-scope-buttons` anchor: `forkScopeButtonsReplaceMenu()` hides
 * upstream's dropdown (so its confirm dialog can never open) and
 * `<ForkApprovalScopeButtons />` renders in its place. Both follow the fork-mode
 * switch, so upstream's approval tests see upstream's dropdown.
 */

import type { FC } from 'react'

import { Button } from '@/components/ui/button'
import { useI18n } from '@/i18n'
import { Loader2 } from '@/lib/icons'

import { forkUiEnabled } from './fork-mode'

type ScopeChoice = 'session' | 'always'

export interface ForkApprovalScopeButtonsProps {
  allowAlways: boolean
  allowSession: boolean
  busy: boolean
  respond: (choice: ScopeChoice) => unknown
  submitting: string | null
}

/** True when the inline buttons replace upstream's options dropdown. */
export function forkScopeButtonsReplaceMenu(): boolean {
  return forkUiEnabled()
}

export const ForkApprovalScopeButtons: FC<ForkApprovalScopeButtonsProps> = ({
  allowAlways,
  allowSession,
  busy,
  respond,
  submitting
}) => {
  const { t } = useI18n()
  const copy = t.assistant.approval

  if (!forkScopeButtonsReplaceMenu()) {
    return null
  }

  return (
    <>
      {allowSession && (
        <Button
          data-approval-session=""
          disabled={busy}
          onClick={() => void respond('session')}
          size="sm"
          variant="secondary"
        >
          {submitting === 'session' ? <Loader2 className="size-3 animate-spin" /> : copy.allowSession}
        </Button>
      )}
      {allowAlways && (
        <Button
          data-approval-always=""
          disabled={busy}
          onClick={() => void respond('always')}
          size="sm"
          variant="secondary"
        >
          {submitting === 'always' ? <Loader2 className="size-3 animate-spin" /> : copy.alwaysAllow}
        </Button>
      )}
    </>
  )
}
