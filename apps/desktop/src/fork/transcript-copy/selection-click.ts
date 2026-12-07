/**
 * Fork (D5): a click that selects text never opens the user-bubble editor.
 *
 * Upstream opens the edit composer on the first click, so the first click of a
 * double-click swaps the bubble for the editor before the second click lands
 * and the word is never selected. The fork defers a lone mouse click by one
 * double-click interval and lets any follow-up click cancel it.
 */
import { useAui } from '@assistant-ui/react'
import { type MouseEvent, useCallback, useEffect, useRef } from 'react'

import { triggerHaptic } from '@/lib/haptics'
import { notifyThreadEditOpen } from '@/store/thread-scroll'

/**
 * How long a lone mouse click on a user bubble waits before opening the edit
 * composer, so the second click of a double-click can cancel it. Same pattern
 * (and order of magnitude) as the review file tree's single/double split.
 */
export const EDIT_CLICK_DELAY_MS = 300

/** Same check as upstream's `hasTextSelection` in thread/user-message.tsx. */
function hasTextSelection(): boolean {
  const selection = typeof window === 'undefined' ? null : window.getSelection()

  return Boolean(selection && !selection.isCollapsed && selection.toString().length > 0)
}

/**
 * True when this click is part of a text-selection gesture, so the bubble's
 * own action (open the editor / toggle the clamp) must stand down.
 *
 * A finished drag-select leaves a live highlight, but a DOUBLE-click's
 * word-select is applied by the browser AFTER the second `click` dispatches:
 * at handler time the selection still reads collapsed. `detail >= 2` catches
 * the double/triple click by the gesture itself.
 */
export function isSelectionClick(event: { detail: number }): boolean {
  return event.detail >= 2 || hasTextSelection()
}

/** Watch-window bubble: a multi-click selects a word instead of toggling the clamp twice. */
export function stopMultiClick(event: MouseEvent): void {
  if (event.detail >= 2) {
    event.stopPropagation()
  }
}

/**
 * The editable bubble's click handler. The bubble stays inside upstream's
 * `ActionBarPrimitive.Edit`, which begins the edit after the child's handler
 * unless the click is default-prevented, so this handler always prevents it
 * and opens the editor itself:
 *
 * - a selection click (multi-click or live highlight) never opens it;
 * - keyboard activation (Enter/Space, `detail === 0`) opens it at once;
 * - a mouse click (`detail === 1`) opens it after `EDIT_CLICK_DELAY_MS`,
 *   unless a follow-up click cancels it or a drag left a highlight.
 */
export function useDeferredSingleClickEdit(): (event: MouseEvent) => void {
  const aui = useAui()
  const timerRef = useRef<null | ReturnType<typeof setTimeout>>(null)

  const cancel = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  useEffect(() => cancel, [cancel])

  const open = useCallback(() => {
    triggerHaptic('selection')
    // Escape the scroll-follow before the editor's layout lands.
    notifyThreadEditOpen()
    aui.composer().beginEdit()
  }, [aui])

  return useCallback(
    (event: MouseEvent) => {
      event.preventDefault()
      cancel()

      if (isSelectionClick(event)) {
        event.stopPropagation()

        return
      }

      if (event.detail === 0) {
        open()

        return
      }

      timerRef.current = setTimeout(() => {
        timerRef.current = null

        if (!hasTextSelection()) {
          open()
        }
      }, EDIT_CLICK_DELAY_MS)
    },
    [cancel, open]
  )
}
