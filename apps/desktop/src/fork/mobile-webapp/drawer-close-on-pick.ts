/** Fork-owned — iOS bug 4: picking a session leaves the sidebar drawer open.
 *
 *  Below the sidebar-collapse breakpoint the sessions sidebar is a narrow
 *  overlay (pane-shell narrow-overlays.tsx) that the browser host closes only
 *  on a tap OUTSIDE it, the toggle or Escape. On a phone the drawer covers most
 *  of the screen, so after picking a chat the user still sees the drawer, not
 *  the chat. A tap inside a revealed drawer that picks a row (a session or bot
 *  row) or navigates (the route changes: New session, Capabilities, ...) now
 *  closes it through the overlay's own close event. Disclosure carets, filters
 *  and menus inside the drawer neither pick a row nor navigate, so they keep it. */
import { PANE_TOGGLE_REVEAL_EVENT } from '@/components/pane-shell'

const PICK_ROW = '[data-slot="row-button"]'

export function installDrawerCloseOnPick(doc: Document): () => void {
  const win = doc.defaultView

  if (!win) {
    return () => {}
  }

  const timers = new Set<number>()

  const onClick = (event: MouseEvent) => {
    const target = event.target instanceof Element ? event.target : null
    const overlay = target?.closest('[data-narrow-overlay]')
    const id = overlay?.getAttribute('data-narrow-overlay')

    if (!target || !id) {
      return
    }

    const picked = Boolean(target.closest(PICK_ROW))
    const before = win.location.href

    // After the pick's own handlers (and any route change they start) ran.
    const timer = win.setTimeout(() => {
      timers.delete(timer)

      if (picked || win.location.href !== before) {
        win.dispatchEvent(new CustomEvent(PANE_TOGGLE_REVEAL_EVENT, { detail: { id, mode: 'close' } }))
      }
    }, 0)

    timers.add(timer)
  }

  // Capture phase: read the route BEFORE the pick's own handlers (React's, at
  // #root) navigate, then judge it once they ran.
  doc.addEventListener('click', onClick, true)

  return () => {
    doc.removeEventListener('click', onClick, true)
    timers.forEach(timer => win.clearTimeout(timer))
  }
}
