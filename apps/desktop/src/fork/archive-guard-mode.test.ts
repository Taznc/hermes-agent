import { afterEach, describe, expect, it } from 'vitest'

import { forkArchiveGuardActive } from './archive-guard'
import { setForkUiEnabled } from './fork-mode'

describe('active-work-archive-guard anchor switch', () => {
  afterEach(() => setForkUiEnabled(true))

  it('consults the guard whenever fork UI is on (the app default)', () => {
    setForkUiEnabled(true)
    expect(forkArchiveGuardActive()).toBe(true)
  })

  it('skips the guard under upstream tests, keeping archive synchronous up to the server mutation', () => {
    setForkUiEnabled(false)
    expect(forkArchiveGuardActive()).toBe(false)
  })
})
