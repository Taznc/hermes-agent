/** Fork-owned: one-finger tap detection shared by the mobile Webapp fixes.
 *  A tap is a single touch that lifts within TAP_MAX_MS and TAP_MAX_MOVE_PX of
 *  where it began: a scroll, drag, pinch or long press (iOS hands that to text
 *  selection) is never a tap. */

export const TAP_MAX_MOVE_PX = 10
export const TAP_MAX_MS = 700

export type TapHandler = (event: TouchEvent, target: Element) => void

interface TapStart {
  at: number
  target: Element
  x: number
  y: number
}

const moved = (from: TapStart, touch: { clientX: number; clientY: number }) =>
  Math.hypot(touch.clientX - from.x, touch.clientY - from.y) > TAP_MAX_MOVE_PX

/** Calls *handler* from the touchend of every tap. The touchend listener is not
 *  passive, so a handler may preventDefault() it to cancel the synthetic mouse
 *  events and click that follow; it runs in the user gesture, so focus() and a
 *  file input's click() keep their activation (iOS needs both). */
export function onTap(doc: Document, handler: TapHandler): () => void {
  let start: null | TapStart = null

  const down = (event: TouchEvent) => {
    const touch = event.touches.length === 1 ? event.touches[0] : undefined
    start =
      touch && event.target instanceof Element
        ? { at: event.timeStamp, target: event.target, x: touch.clientX, y: touch.clientY }
        : null
  }

  const move = (event: TouchEvent) => {
    const touch = event.touches.length === 1 ? event.touches[0] : undefined

    if (start && (!touch || moved(start, touch))) {
      start = null
    }
  }

  const up = (event: TouchEvent) => {
    const began = start
    start = null
    const touch = event.changedTouches[0]

    if (!began || !touch || event.touches.length > 0 || moved(began, touch)) {
      return
    }

    if (event.timeStamp - began.at > TAP_MAX_MS) {
      return
    }

    handler(event, began.target)
  }

  const cancel = () => {
    start = null
  }

  doc.addEventListener('touchstart', down, { capture: true, passive: true })
  doc.addEventListener('touchmove', move, { capture: true, passive: true })
  doc.addEventListener('touchcancel', cancel, { capture: true, passive: true })
  // Bubble phase: React's own handlers (delegated at #root) run first, so an
  // upstream touch handler that already acted can mark the event handled.
  doc.addEventListener('touchend', up, { passive: false })

  return () => {
    doc.removeEventListener('touchstart', down, { capture: true })
    doc.removeEventListener('touchmove', move, { capture: true })
    doc.removeEventListener('touchcancel', cancel, { capture: true })
    doc.removeEventListener('touchend', up)
  }
}
