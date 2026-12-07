/** Test helpers: dispatch a one-finger touch sequence the way iOS Safari does. */

interface Point {
  clientX: number
  clientY: number
}

function touchEvent(type: string, target: EventTarget, touches: Point[], changed: Point[]): Event {
  const event = new Event(type, { bubbles: true, cancelable: true })
  const list = (points: Point[]) => points.map(point => ({ ...point, target }))
  Object.defineProperty(event, 'touches', { value: list(touches) })
  Object.defineProperty(event, 'changedTouches', { value: list(changed) })
  target.dispatchEvent(event)

  return event
}

/** touchstart -> (optional touchmove) -> touchend on *target*; returns the touchend. */
export function tap(target: EventTarget, options: { from?: Point; to?: Point } = {}): Event {
  const from = options.from ?? { clientX: 10, clientY: 10 }
  const to = options.to ?? from
  touchEvent('touchstart', target, [from], [from])

  if (to !== from) {
    touchEvent('touchmove', target, [to], [to])
  }

  return touchEvent('touchend', target, [], [to])
}
