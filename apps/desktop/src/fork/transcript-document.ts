/**
 * Fork-owned: the transcript selects and copies like a document (decision D5).
 *
 * Two parts, both reached from the `transcript-document` anchor in
 * components/assistant-ui/thread/assistant-message.tsx:
 *
 * - `forkTapback` turns off upstream's double-click heart. In the fork a
 *   double-click in the transcript selects a word, as in any document; the
 *   reaction picker still offers the heart.
 * - `transcript-document.css` holds the user-select rules that make one drag
 *   select across replies, tool cards and prompts. It is imported here so it
 *   loads after `styles.css` (main.tsx imports that first), and it wins the
 *   cascade ties it needs on source order.
 *
 * Upstream tests run with fork UI off (fork-test seam), so they still see the
 * gesture; src/fork/transcript-document.test.tsx covers the fork behaviour.
 */
import './transcript-document.css'

import { forkUiEnabled } from './fork-mode'

/** Upstream's double-click handler, or none while fork UI is on. */
export function forkTapback<T>(onDoubleClick: T | undefined): T | undefined {
  return forkUiEnabled() ? undefined : onDoubleClick
}
