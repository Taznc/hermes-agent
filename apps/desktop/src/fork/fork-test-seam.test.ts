/**
 * @vitest-environment node
 * (esbuild's API refuses jsdom's foreign Uint8Array realm.)
 */

import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { build, type Metafile } from 'esbuild'
import { describe, expect, it } from 'vitest'

import { forkUiEnabled, isForkTestFile, setForkUiEnabled } from './fork-mode'
import { FORK_MODE_SETUP_FILE } from './fork-test-seam'

const DESKTOP_ROOT = fileURLToPath(new URL('../../', import.meta.url))
const FLAG = Symbol.for('hermes.fork.ui-enabled')
const flagValue = () => (globalThis as unknown as Record<symbol, unknown>)[FLAG]

// The renderer's entry points: index.html loads src/entry.ts (which dynamically
// imports main.tsx); index-web.html loads the remaining three.
const APP_ENTRIES = ['src/entry.ts', 'src/main.tsx', 'src/web-bridge-shim.ts', 'src/fork/web-viewport.ts']

const ASSET_LOADERS = Object.fromEntries(
  ['.css', '.svg', '.png', '.jpg', '.gif', '.webp', '.avif', '.ico', '.woff', '.woff2', '.ttf', '.mp3', '.wav', '.md'].map(
    ext => [ext, 'empty' as const]
  )
)

/** Every source module the given entries reach, relative to apps/desktop. */
async function moduleGraph(entryPoints: string[]): Promise<string[]> {
  const { metafile } = await build({
    absWorkingDir: DESKTOP_ROOT,
    entryPoints,
    bundle: true,
    splitting: true,
    format: 'esm',
    outdir: 'graph-probe',
    write: false,
    metafile: true,
    logLevel: 'silent',
    packages: 'external',
    loader: ASSET_LOADERS,
    plugins: [
      {
        // Vite query imports (`?raw`, `?url`, `?worker`) are assets, not modules.
        name: 'vite-query-imports',
        setup(b) {
          b.onResolve({ filter: /\?/ }, args => ({ path: args.path, external: true }))
        }
      }
    ]
  })

  return Object.keys((metafile as Metafile).inputs)
}

describe('fork-test seam', () => {
  it('ran for this src/fork file and switched fork UI on', () => {
    expect(flagValue()).toBe(true)
    expect(forkUiEnabled()).toBe(true)
  })

  it('lets a test switch fork UI off', () => {
    setForkUiEnabled(false)

    expect(forkUiEnabled()).toBe(false)
  })

  it('resets a toggle to the file default after each test', () => {
    expect(flagValue()).toBe(true)
  })

  it('keeps the production default on when nothing has set the flag', () => {
    delete (globalThis as unknown as Record<symbol, unknown>)[FLAG]

    expect(forkUiEnabled()).toBe(true)
  })

  it.each([
    ['src/fork/approval-scope-buttons.test.tsx', true],
    ['src/fork/kanban/board-page.test.tsx', true],
    ['src\\fork\\kanban\\board-page.test.tsx', true],
    ['src/app/chat/tool/approval.test.tsx', false],
    ['src/forked/x.test.ts', false],
    ['electron/fork/x.test.ts', false]
  ])('decides fork UI for %s: %s', (path, on) => {
    expect(isForkTestFile(path)).toBe(on)
  })

  it('points the config hook at a setup file that exists', () => {
    expect(existsSync(join(DESKTOP_ROOT, FORK_MODE_SETUP_FILE))).toBe(true)
  })

  it('keeps the seam out of the app bundle', async () => {
    const graph = await moduleGraph(APP_ENTRIES)

    // Non-vacuous: the probe really walked the app.
    expect(graph).toEqual(expect.arrayContaining(['src/main.tsx', 'src/fork/web-viewport.ts']))
    expect(graph.length).toBeGreaterThan(500)

    expect(graph.filter(p => p === 'src/fork/fork-test-seam.ts' || p.startsWith('src/fork/test/'))).toEqual([])
  }, 60_000)

  it('keeps the switch import-free, so app code reading it pulls in nothing else', async () => {
    expect(await moduleGraph(['src/fork/fork-mode.ts'])).toEqual(['src/fork/fork-mode.ts'])
  })
})
