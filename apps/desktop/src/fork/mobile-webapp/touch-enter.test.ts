// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { $touchPointer } from '@/lib/touch-interaction'

import { installTouchEnterNewline, touchEnterInsertsNewline } from './touch-enter'

function mountEditor(withCompletions = false) {
  document.body.innerHTML = `
    <form data-slot="composer-root">
      ${withCompletions ? '<div data-slot="composer-completion-drawer"></div>' : ''}
      <div data-slot="composer-rich-input" contenteditable="true"></div>
    </form>`

  return document.querySelector<HTMLElement>('[data-slot="composer-rich-input"]')!
}

const enter = (target: HTMLElement, init: KeyboardEventInit = {}) =>
  new KeyboardEvent('keydown', { bubbles: true, cancelable: true, key: 'Enter', ...init })

function keydownOn(target: HTMLElement, init: KeyboardEventInit = {}) {
  const event = enter(target, init)
  Object.defineProperty(event, 'target', { value: target })

  return event
}

describe('touch Return inserts a newline (iOS bug 3)', () => {
  let uninstall = () => {}

  afterEach(() => {
    uninstall()
    $touchPointer.set(false)
    document.body.innerHTML = ''
  })

  it('takes a plain Return in the composer on a touch layout', () => {
    const editor = mountEditor()

    expect(touchEnterInsertsNewline(keydownOn(editor), true)).toBe(true)
  })

  it('keeps desktop Enter, modified Enter, IME commits and completion picks', () => {
    const editor = mountEditor()

    expect(touchEnterInsertsNewline(keydownOn(editor), false)).toBe(false)
    expect(touchEnterInsertsNewline(keydownOn(editor, { shiftKey: true }), true)).toBe(false)
    expect(touchEnterInsertsNewline(keydownOn(editor, { ctrlKey: true }), true)).toBe(false)
    expect(touchEnterInsertsNewline(keydownOn(editor, { metaKey: true }), true)).toBe(false)
    expect(touchEnterInsertsNewline(keydownOn(editor, { isComposing: true }), true)).toBe(false)
    expect(touchEnterInsertsNewline(keydownOn(editor, { key: 'a' }), true)).toBe(false)

    const withList = mountEditor(true)
    expect(touchEnterInsertsNewline(keydownOn(withList), true)).toBe(false)
  })

  it('never reaches the composer keydown handler, and the browser default (newline) is kept', () => {
    const editor = mountEditor()
    const reactRootHandler = vi.fn()
    document.body.addEventListener('keydown', reactRootHandler)
    $touchPointer.set(true)
    uninstall = installTouchEnterNewline(document)

    const event = enter(editor)
    editor.dispatchEvent(event)

    expect(reactRootHandler).not.toHaveBeenCalled()
    expect(event.defaultPrevented).toBe(false)

    // Desktop layout: Enter still reaches the composer (which sends).
    $touchPointer.set(false)
    editor.dispatchEvent(enter(editor))
    expect(reactRootHandler).toHaveBeenCalledTimes(1)
  })
})
