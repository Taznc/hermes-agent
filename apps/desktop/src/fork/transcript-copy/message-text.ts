/**
 * Fork (D5): resolve the whole chat message a right-click landed in, so the app
 * menu can offer "Copy message". Reached from the `transcript-copy` anchor in
 * app/context-menu/target.ts.
 *
 * Upstream rows stay unmodified: rendered chrome (timestamp, reaction badge,
 * checkpoint controls) is stripped by selector. Only the user bubble stamps its
 * copy text, because what it copies (prompt plus attachment refs) is not what
 * its root renders.
 */
import { forkUiEnabled } from '../fork-mode'

/** Assistant replies expose their rendered body; user prompts and system rows their root. */
export const MESSAGE_BODY_SELECTOR = [
  '[data-slot="aui_assistant-message-content"]',
  '[data-slot="aui_user-message-root"]',
  '[data-slot="aui_system-message-root"]'
].join(', ')

/** Set on an element inside a message root whose copy text differs from what it renders. */
export const MESSAGE_COPY_TEXT_ATTR = 'data-message-copy-text'

/** Rendered chrome a message row carries besides its text. */
export const MESSAGE_CHROME_SELECTOR = [
  '[data-slot="timeline-timestamp"]',
  '[data-slot="aui_msg-reactions"]',
  '.checkpoint-container'
].join(', ')

/**
 * Text of `node` without its chrome. A subtree with no chrome is read whole
 * through `innerText`, which keeps rendered line breaks (paragraphs, pre-wrap);
 * `textContent` is the fallback where layout is unavailable.
 */
function textWithoutChrome(node: Node): string {
  if (!(node instanceof Element)) {
    return node.nodeType === Node.TEXT_NODE ? (node.textContent ?? '') : ''
  }

  if (node.matches(MESSAGE_CHROME_SELECTOR)) {
    return ''
  }

  if (node.querySelector(MESSAGE_CHROME_SELECTOR)) {
    return Array.from(node.childNodes, textWithoutChrome).join('')
  }

  return (node instanceof HTMLElement ? node.innerText : undefined) ?? node.textContent ?? ''
}

/** The text "Copy message" yields for a click on `element`, or '' outside any message. */
export function messageTextAt(element: Element | null): string {
  const root = element?.closest(MESSAGE_BODY_SELECTOR)

  if (!root) {
    return ''
  }

  const stamped = root.matches(`[${MESSAGE_COPY_TEXT_ATTR}]`) ? root : root.querySelector(`[${MESSAGE_COPY_TEXT_ATTR}]`)

  return (stamped ? (stamped.getAttribute(MESSAGE_COPY_TEXT_ATTR) ?? '') : textWithoutChrome(root)).trim()
}

/** Spread into upstream's resolved context-menu target; empty while fork UI is off. */
export function forkMessageTarget(element: Element | null): { messageText?: string } {
  return forkUiEnabled() ? { messageText: messageTextAt(element) } : {}
}
