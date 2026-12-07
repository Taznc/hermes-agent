/**
 * Fork-mode switch for desktop UI behaviours that differ from upstream.
 *
 * Production default is ON. Nothing in the app writes the flag, so
 * `forkUiEnabled()` is true there. Only the vitest seam turns it off, for test
 * files outside `src/fork/` (`src/fork/test/fork-mode.setup.ts`, wired by the
 * `fork-test-seam` anchor in vitest.config.ts). Upstream's tests then assert
 * upstream behaviour, and fork behaviour is tested from `src/fork/`.
 *
 * The flag lives on globalThis, not in module state, so it survives the
 * `vi.resetModules()` + re-import pattern that many upstream tests use.
 *
 * Keep this module free of imports: app code reads the switch, and importing it
 * must never pull test tooling into the bundle.
 */

const FLAG = Symbol.for('hermes.fork.ui-enabled')

type FlagHost = Record<symbol, boolean | undefined>

/** Test files under this desktop-relative directory run with fork UI on. */
export const FORK_TESTS_ROOT = 'src/fork/'

export function forkUiEnabled(): boolean {
  return (globalThis as unknown as FlagHost)[FLAG] !== false
}

/** Test-only: set by the vitest seam; a test may also toggle it inside a test. */
export function setForkUiEnabled(enabled: boolean): void {
  ;(globalThis as unknown as FlagHost)[FLAG] = enabled
}

/** Whether a test file (path relative to apps/desktop) runs with fork UI on. */
export function isForkTestFile(relativeTestPath: string): boolean {
  return relativeTestPath.replaceAll('\\', '/').startsWith(FORK_TESTS_ROOT)
}
