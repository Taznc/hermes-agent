/**
 * vitest.config.ts side of the fork-test seam (anchor `fork-test-seam`).
 *
 * Adds the fork-mode setup file to the jsdom UI project. That setup turns fork
 * UI behaviours off for upstream test files, so they can stay byte-identical
 * to upstream, and leaves them on for tests under `src/fork/`.
 *
 * Config-time only. App code never imports this module or the setup file;
 * fork-test-seam.test.ts checks the app's module graph for that.
 */

import type { TestProjectConfiguration } from 'vitest/config'

import { FORK_TESTS_ROOT } from './fork-mode'

/** Relative to apps/desktop, where vitest.config.ts resolves setupFiles. */
export const FORK_MODE_SETUP_FILE = `./${FORK_TESTS_ROOT}test/fork-mode.setup.ts`

/** Appends the fork-mode setup after the project's own setup files. */
export function withForkTestSeam(project: TestProjectConfiguration): void {
  if (typeof project !== 'object' || project instanceof Promise || !project.test) {
    throw new Error('fork-test-seam: expected an inline vitest project with a `test` block')
  }

  const own = project.test.setupFiles ?? []
  project.test.setupFiles = [...(Array.isArray(own) ? own : [own]), FORK_MODE_SETUP_FILE]
}
