/** Fork-owned — iOS bug 3: Return sends instead of inserting a newline.
 *
 *  A phone's soft keyboard has one Return key and no Shift+Return, so the
 *  composer's desktop rule (Enter sends, Shift+Enter breaks the line) leaves no
 *  way to write a second line, and a stray Return sends a half-written prompt.
 *  On a touch-layout browser host (coarse pointer / no hover, the same query
 *  upstream's touch layout keys on), plain Return now inserts a newline and the
 *  Send button sends. Hardware keyboards on such devices keep Ctrl/Cmd+Enter
 *  (queue/send shortcuts) untouched; only an unmodified Enter is taken.
 *
 *  Mechanism: a capture-phase keydown listener on the document stops the event
 *  before React's root listener sees it, without preventDefault(), so the
 *  contentEditable inserts the line break natively, exactly like the
 *  Shift+Enter path the composer already relies on. An open completion list
 *  still takes Return as its pick. */
import { RICH_INPUT_SLOT } from '@/app/chat/composer/rich-editor'
import { $touchPointer } from '@/lib/touch-interaction'

export function touchEnterInsertsNewline(event: KeyboardEvent, touch: boolean = $touchPointer.get()): boolean {
  if (
    !touch ||
    event.key !== 'Enter' ||
    event.shiftKey ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey ||
    event.isComposing ||
    // An IME commit (legacy VK_PROCESSKEY), never a user Return.
    event.keyCode === 229
  ) {
    return false
  }

  const target = event.target

  if (!(target instanceof HTMLElement) || target.getAttribute('data-slot') !== RICH_INPUT_SLOT) {
    return false
  }

  return !target.closest('[data-slot="composer-root"]')?.querySelector('[data-slot="composer-completion-drawer"]')
}

export function installTouchEnterNewline(doc: Document): () => void {
  const onKeyDown = (event: KeyboardEvent) => {
    if (touchEnterInsertsNewline(event)) {
      event.stopPropagation()
    }
  }

  doc.addEventListener('keydown', onKeyDown, true)

  return () => doc.removeEventListener('keydown', onKeyDown, true)
}
