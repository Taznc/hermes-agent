// @vitest-environment jsdom
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { afterEach, describe, expect, it } from 'vitest'

import { forkFloatingPetProps } from './pet'
import { appleTouchTyping } from './text-entry'

import { installForkMobileWebapp } from '.'

const css = readFileSync(join(__dirname, 'mobile-webapp.css'), 'utf8')

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1'
const IPAD_DESKTOP_MODE = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15'

describe('mobile Webapp host gating', () => {
  afterEach(() => {
    delete document.documentElement.dataset.hermesDesktopHost
  })

  it('installs nothing outside the browser host (native Desktop)', () => {
    const before = document.documentElement.dataset.hermesDesktopHost
    expect(before).toBeUndefined()
    // A no-op uninstall and no listeners: Enter on a native composer is untouched.
    expect(installForkMobileWebapp(document)()).toBeUndefined()
  })
})

describe('autocorrect on Apple touch hardware (iOS bug 6)', () => {
  afterEach(() => {
    delete document.documentElement.dataset.hermesDesktopHost
  })

  it('keeps casing/correction/spelling on for iPhone and iPad (incl. desktop-class iPad) in the browser host', () => {
    document.documentElement.dataset.hermesDesktopHost = 'browser'

    expect(appleTouchTyping({ maxTouchPoints: 5, userAgent: IPHONE })).toBe(true)
    expect(appleTouchTyping({ maxTouchPoints: 5, userAgent: IPAD_DESKTOP_MODE })).toBe(true)
  })

  it('leaves a Mac, non-Apple devices and native Desktop alone', () => {
    document.documentElement.dataset.hermesDesktopHost = 'browser'
    expect(appleTouchTyping({ maxTouchPoints: 0, userAgent: IPAD_DESKTOP_MODE })).toBe(false)
    expect(appleTouchTyping({ maxTouchPoints: 5, userAgent: 'Mozilla/5.0 (Linux; Android 15)' })).toBe(false)

    delete document.documentElement.dataset.hermesDesktopHost
    expect(appleTouchTyping({ maxTouchPoints: 5, userAgent: IPHONE })).toBe(false)
  })
})

describe('phone drawer layout (iOS bug 5)', () => {
  const touchBlock = css.slice(css.indexOf('@media (hover: none), (pointer: coarse)'))

  it('scopes every rule to the touch layout of the browser host', () => {
    expect(touchBlock.length).toBeGreaterThan(0)
    const selectors = touchBlock.match(/^\s*html[^{]+\{/gm) ?? []
    expect(selectors.length).toBe(3)
    selectors.forEach(selector => expect(selector).toContain("html[data-hermes-desktop-host='browser']"))
  })

  it('hides shortcut chips, the pet under an open drawer, and spaces the drawer tabs from the toggle', () => {
    expect(touchBlock).toMatch(/\[data-slot='kbd-group'\]\s*\{\s*display: none/)
    expect(touchBlock).toMatch(/body:has\(\[data-narrow-overlay\]\) \[data-fork-floating-pet\]\s*\{\s*display: none/)
    expect(touchBlock).toMatch(/\[data-narrow-overlay\] > :first-child:not\(\[aria-hidden\]\)\s*\{\s*margin-top/)
  })

  it('marks the floating pet with the attribute the drawer rule hides', () => {
    expect(forkFloatingPetProps).toEqual({ 'data-fork-floating-pet': '' })
    expect(touchBlock).toContain('[data-fork-floating-pet]')
  })
})
