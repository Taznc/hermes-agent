/**
 * Vitest setup for the fork-test seam (added by src/fork/fork-test-seam.ts).
 *
 * Runs before each UI test file. Fork UI behaviours are on for files under
 * src/fork/ and off for every other (upstream) file. A test may toggle the
 * switch with `setForkUiEnabled`; it is reset to the file default after each
 * test, so one test's toggle cannot leak into the next.
 */

import { relative, resolve } from 'node:path'

import { afterEach, expect } from 'vitest'

import { isForkTestFile, setForkUiEnabled } from '../fork-mode'

const DESKTOP_ROOT = resolve(import.meta.dirname, '../../..')
const testPath = expect.getState().testPath

if (!testPath) {
  throw new Error('fork-test-seam: vitest did not expose the test file path')
}

const fileDefault = isForkTestFile(relative(DESKTOP_ROOT, testPath))

setForkUiEnabled(fileDefault)
afterEach(() => setForkUiEnabled(fileDefault))
