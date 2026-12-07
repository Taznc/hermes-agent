/** Fork-owned — iOS bug 1: tapping the composer does not open the keyboard.
 *
 *  On a phone the composer is a rounded box ~90px tall, but its editable line
 *  is only the top ~32px; the rest is the controls row and padding. Upstream's
 *  touchTapFocusHandlers (composer/touch-text-entry.ts) focuses the editor only
 *  for taps ON the editor, so a tap anywhere else in the box (the visible
 *  "text field") does nothing: no focus, no keyboard. This focuses the editor
 *  from the touchend of a tap on any non-control part of the composer surface;
 *  focus() inside touchend runs in the user gesture, so iOS opens the keyboard. */
import { placeCaretEnd, RICH_INPUT_SLOT } from '@/app/chat/composer/rich-editor'

import { onTap } from './tap'

/** Anything with its own tap behavior keeps it. */
const OWN_TAP =
  'button, a[href], input, textarea, select, label, [role="button"], [role="menuitem"], [role="option"], [role="tab"], [contenteditable]:not([contenteditable="false"]), [data-slot="composer-completion-drawer"], [data-radix-popper-content-wrapper]'

/** The editor a tap on *target* should focus, or null when the tap belongs to
 *  something else (a control, the editor itself, a disabled or focused editor). */
export function composerEditorForTap(target: Element, doc: Document = document): HTMLElement | null {
  const surface = target.closest('[data-slot="composer-surface"]')

  if (!surface || target.closest(OWN_TAP)) {
    return null
  }

  const editor = surface.querySelector<HTMLElement>(`[data-slot="${RICH_INPUT_SLOT}"]`)

  if (!editor || editor.getAttribute('contenteditable') !== 'true' || doc.activeElement === editor) {
    return null
  }

  return editor
}

export function installComposerTapFocus(doc: Document): () => void {
  return onTap(doc, (event, target) => {
    const editor = composerEditorForTap(target, doc)

    if (!editor) {
      return
    }

    // No synthetic click into the padding afterwards: it could only blur.
    event.preventDefault()
    editor.focus()
    placeCaretEnd(editor)
  })
}
