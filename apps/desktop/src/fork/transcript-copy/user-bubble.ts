/**
 * Fork (D5): the user bubble copies and selects like a document. Reached from
 * the `transcript-copy` and `transcript-copy-edit` anchors in
 * components/assistant-ui/thread/user-message.tsx, which spread the returned
 * props AFTER upstream's own, so each key here overrides upstream's.
 *
 * - `bubble` (right-click host): claims right-click for the reaction picker
 *   only while the picker can open. With reactions off there is no gesture to
 *   protect, so the shared app menu takes it and offers Copy message. Also
 *   stamps what Copy message yields: the prompt plus its attachment refs, never
 *   the timestamp, reaction badge or checkpoint labels the root also renders.
 * - `edit` (editable bubble): deferred single-click edit (selection-click.ts);
 *   upstream's pointer-down hook is dropped because the edit may not follow.
 * - `readOnly` (watch-window bubble): a multi-click does not toggle the clamp.
 *
 * While fork UI is off (upstream tests) every spread is empty.
 */
import { useAuiState } from '@assistant-ui/react'
import { useStore } from '@nanostores/react'
import type { MouseEvent } from 'react'

import { messageAttachmentRefs, messageContentText } from '@/components/assistant-ui/thread/content'
import { $reactionsEnabled } from '@/store/reactions-enabled'
import { isWatchWindow } from '@/store/windows'

import { forkUiEnabled } from '../fork-mode'

import { MESSAGE_COPY_TEXT_ATTR } from './message-text'
import { usePickerCopy } from './picker-copy'
import { stopMultiClick, useDeferredSingleClickEdit } from './selection-click'

export interface ForkUserBubble {
  bubble: { 'data-context-menu-skip'?: string; [MESSAGE_COPY_TEXT_ATTR]?: string }
  edit: { onClick?: (event: MouseEvent) => void; onPointerDown?: undefined }
  readOnly: { onClickCapture?: (event: MouseEvent) => void }
}

const UPSTREAM: ForkUserBubble = { bubble: {}, edit: {}, readOnly: {} }

export function useForkUserBubble(pickerOpen: boolean, setPickerOpen: (open: boolean) => void): ForkUserBubble {
  const enabled = forkUiEnabled()
  const reactionsEnabled = useStore($reactionsEnabled)
  const onEditClick = useDeferredSingleClickEdit()

  const copyText = useAuiState(s => {
    const custom = (s.message.metadata?.custom ?? {}) as { attachmentRefs?: unknown }

    return [messageContentText(s.message.content).trim(), ...messageAttachmentRefs(custom.attachmentRefs)]
      .filter(Boolean)
      .join('\n')
  })

  usePickerCopy(enabled && pickerOpen ? copyText : null, setPickerOpen)

  if (!enabled) {
    return UPSTREAM
  }

  return {
    bubble: {
      'data-context-menu-skip': isWatchWindow() || !reactionsEnabled ? undefined : '',
      [MESSAGE_COPY_TEXT_ATTR]: copyText
    },
    edit: { onClick: onEditClick, onPointerDown: undefined },
    readOnly: { onClickCapture: stopMultiClick }
  }
}
