// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import { composerEditorForTap, installComposerTapFocus } from './composer-tap-focus'
import { tap } from './test/touch'

function mountComposer(editable = 'true') {
  document.body.innerHTML = `
    <form data-slot="composer-root">
      <div data-slot="composer-surface">
        <div data-slot="composer-fade">
          <div class="row">
            <div data-testid="input-wrap"><div data-slot="composer-rich-input" contenteditable="${editable}" tabindex="0">draft</div></div>
            <div data-testid="controls-gap"><button type="submit">Send</button></div>
          </div>
        </div>
      </div>
    </form>`

  return {
    editor: document.querySelector<HTMLElement>('[data-slot="composer-rich-input"]')!,
    gap: document.querySelector<HTMLElement>('[data-testid="controls-gap"]')!,
    padding: document.querySelector<HTMLElement>('[data-slot="composer-fade"]')!,
    send: document.querySelector<HTMLElement>('button')!
  }
}

describe('composer tap focus (iOS bug 1)', () => {
  let uninstall = () => {}

  afterEach(() => {
    uninstall()
    document.body.innerHTML = ''
  })

  it('focuses the editor from a tap on the composer box outside the text line', () => {
    const { editor, gap, padding } = mountComposer()
    uninstall = installComposerTapFocus(document)

    const end = tap(padding)

    expect(document.activeElement).toBe(editor)
    // The synthetic click into the padding is cancelled; it could only blur.
    expect(end.defaultPrevented).toBe(true)

    editor.blur()
    tap(gap)
    expect(document.activeElement).toBe(editor)
  })

  it('leaves controls, the editor itself and a disabled editor alone', () => {
    const { editor, send } = mountComposer()

    expect(composerEditorForTap(send)).toBeNull()
    expect(composerEditorForTap(editor)).toBeNull()

    const disabled = mountComposer('false')
    expect(composerEditorForTap(disabled.padding)).toBeNull()
  })

  it('does not treat a scroll (finger moved) as a tap', () => {
    const { padding } = mountComposer()
    uninstall = installComposerTapFocus(document)

    tap(padding, { from: { clientX: 10, clientY: 10 }, to: { clientX: 10, clientY: 60 } })

    expect(document.activeElement).not.toBe(document.querySelector('[data-slot="composer-rich-input"]'))
  })

  it('ignores taps outside any composer', () => {
    document.body.innerHTML = '<div id="x">elsewhere</div>'
    expect(composerEditorForTap(document.getElementById('x')!)).toBeNull()
  })
})
