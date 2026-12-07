/** Fork-owned — iOS bugs 2, 7 and 8: taps that iOS Safari never turns into a click.
 *
 *  Bug 8: Radix dropdown items (the composer "+" menu, and every other menu)
 *  select on `click`. iOS Safari synthesizes that click only after its own
 *  hover/content-change heuristics; when the menu (body pointer-events lock,
 *  highlight-on-focus, re-render under the finger) trips them, the tap is
 *  eaten and onSelect never runs.
 *  Bug 7: "+" > Files opens the browser file picker with input.click(), which
 *  iOS only honours inside a user gesture; a lost or late click leaves no
 *  picker at all ("does nothing").
 *  Bug 2: the composer's Stop (its submit button while a turn runs) is pressed
 *  during streaming, while the transcript and status stack re-render around it
 *  and the keyboard is up; a dropped synthetic click there means no submit, so
 *  no cancel.
 *
 *  Fix: on a TAP over one of those targets, activate it from touchend itself:
 *  preventDefault() (cancels iOS's synthetic mouse events + click, so it can
 *  never fire twice) and element.click(), which runs Radix's own onClick ->
 *  onSelect path / the form's own submit, inside the gesture. Scrolls, drags
 *  and long presses are not taps and keep native behaviour. */
import { onTap } from './tap'

const MENU_ITEM = '[role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"]'

/** The element a tap on *target* should activate, or null to leave it native. */
export function tapActivationTarget(target: Element): HTMLElement | null {
  const item = target.closest<HTMLElement>(MENU_ITEM)

  if (item) {
    const usable =
      item.closest('[data-radix-menu-content]') &&
      !item.hasAttribute('data-disabled') &&
      item.getAttribute('aria-disabled') !== 'true' &&
      // A submenu trigger opens its submenu natively.
      !item.hasAttribute('aria-haspopup')

    return usable ? item : null
  }

  return null
}

export function installTapActivation(doc: Document): () => void {
  return onTap(doc, (event, target) => {
    const element = tapActivationTarget(target)

    if (!element || event.defaultPrevented) {
      return
    }

    event.preventDefault()

    element.click()
  })
}
