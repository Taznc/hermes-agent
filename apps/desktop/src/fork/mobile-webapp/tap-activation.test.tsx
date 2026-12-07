import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'

import { installTapActivation, tapActivationTarget } from './tap-activation'
import { tap } from './test-touch'

describe('tap activation (iOS bugs 2, 7, 8)', () => {
  let uninstall = () => {}

  afterEach(() => {
    uninstall()
    document.body.innerHTML = ''
  })

  it('selects a Radix dropdown item from the tap itself, exactly once', () => {
    const onFiles = vi.fn()
    const onDisabled = vi.fn()
    uninstall = installTapActivation(document)

    render(
      <DropdownMenu defaultOpen>
        <DropdownMenuTrigger>+</DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onSelect={onFiles}>Files</DropdownMenuItem>
          <DropdownMenuItem disabled onSelect={onDisabled}>
            Folder
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    )

    const files = screen.getByRole('menuitem', { name: 'Files' })
    const end = tap(files)

    expect(onFiles).toHaveBeenCalledTimes(1)
    // iOS's own synthetic click is cancelled, so the item can never fire twice.
    expect(end.defaultPrevented).toBe(true)
    expect(tapActivationTarget(screen.queryByText('Folder') ?? document.body)).toBeNull()
  })

  it('opens the file picker inside the tap gesture (Attach > Files)', () => {
    uninstall = installTapActivation(document)
    const inputClick = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})

    const pickFiles = () => {
      // The browser bridge's selectPaths: a hidden file input clicked synchronously.
      const input = document.createElement('input')
      input.type = 'file'
      document.body.append(input)
      input.click()
    }

    render(
      <DropdownMenu defaultOpen>
        <DropdownMenuTrigger>+</DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onSelect={pickFiles}>Files</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    )

    tap(screen.getByRole('menuitem', { name: 'Files' }))

    expect(inputClick).toHaveBeenCalledTimes(1)
    inputClick.mockRestore()
  })

  it('leaves submenu triggers, disabled items and non-menu elements native', () => {
    document.body.innerHTML = `
      <div data-radix-menu-content>
        <div role="menuitem" aria-haspopup="menu" id="sub">More</div>
        <div role="menuitem" data-disabled id="off">Off</div>
      </div>
      <div role="menuitem" id="loose">not in a menu</div>
      <button id="plain">plain</button>`

    for (const id of ['sub', 'off', 'loose', 'plain']) {
      expect(tapActivationTarget(document.getElementById(id)!)).toBeNull()
    }
  })

})
