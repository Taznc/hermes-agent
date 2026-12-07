/**
 * Fork (D5): "Copy message" in the app context menu. Reached from the
 * `transcript-copy` anchor in app/context-menu/app-context-menu.tsx.
 *
 * A selection keeps upstream's Copy first (what you highlighted is what you
 * meant); the whole message follows it in the same group, or stands alone when
 * nothing is selected, so a long reply copies without a drag across it.
 */
import { type FC, isValidElement, type ReactNode } from 'react'

import type { Translations } from '@/i18n'
import { forkThreadCopy } from '@/i18n/fork/overlay'
import { writeClipboardText } from '@/lib/clipboard'

/** The menu row component app-context-menu.tsx renders its own items with. */
export type MenuItem = FC<{ icon?: string; label: string; onSelect: () => void }>

interface MessageCopyTarget {
  editable: HTMLElement | null
  /** Set by `forkMessageTarget` (message-text.ts) while fork UI is on. */
  messageText?: string
}

/** Adds the Copy message row to the DOM menu's sections, in place. */
export function forkMessageCopy(
  sections: ReactNode[][],
  target: MessageCopyTarget,
  t: Translations,
  Item: MenuItem
): void {
  const text = target.messageText

  // An editable has its own edit verbs; a message row is never editable.
  if (!text || target.editable) {
    return
  }

  const item = (
    <Item
      icon="copy"
      key="message-copy"
      label={forkThreadCopy(t.assistant.thread).copyMessage}
      onSelect={() => void writeClipboardText(text)}
    />
  )

  const selectionGroup = sections.find(group =>
    group.some(node => isValidElement(node) && node.key === 'selection-copy')
  )

  if (selectionGroup) {
    selectionGroup.push(item)
  } else {
    sections.push([item])
  }
}
