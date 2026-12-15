import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThumbnailContextMenu, clampMenuPosition, type ContextMenuItem } from './ThumbnailContextMenu';

const originalWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');
const originalHeight = Object.getOwnPropertyDescriptor(window, 'innerHeight');

afterEach(() => {
  if (originalWidth) Object.defineProperty(window, 'innerWidth', originalWidth);
  if (originalHeight) Object.defineProperty(window, 'innerHeight', originalHeight);
});

function item(overrides: Partial<ContextMenuItem> = {}): ContextMenuItem {
  return { id: 'copy', label: '复制图片', onSelect: vi.fn(), ...overrides };
}

describe('ThumbnailContextMenu', () => {
  it('renders an accessible portal menu and invokes enabled items', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const disabledSelect = vi.fn();
    const onClose = vi.fn();
    const { container } = render(
      <ThumbnailContextMenu
        open
        x={20}
        y={30}
        label="图片操作"
        items={[item({ onSelect }), item({ id: 'disabled', label: '不可用', onSelect: disabledSelect, disabled: true })]}
        onClose={onClose}
      />,
    );

    const menu = screen.getByRole('menu', { name: '图片操作' });
    expect(menu.parentElement).toBe(document.body);
    expect(container).not.toContainElement(menu);
    expect(screen.getByRole('menuitem', { name: '不可用' })).toBeDisabled();

    await user.click(screen.getByRole('menuitem', { name: '不可用' }));
    expect(disabledSelect).not.toHaveBeenCalled();

    await user.click(screen.getByRole('menuitem', { name: '复制图片' }));
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closes on Escape without bubbling to underlying dialogs and on outside pointer events', () => {
    const onClose = vi.fn();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    const { rerender } = render(
      <ThumbnailContextMenu open x={10} y={10} items={[item()]} onClose={onClose} />,
    );

    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(behind).not.toHaveBeenCalled();
    document.removeEventListener('keydown', behind);

    rerender(<ThumbnailContextMenu open x={10} y={10} items={[item()]} onClose={onClose} />);
    fireEvent.mouseDown(screen.getByRole('menu'));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.mouseDown(document.body);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('clamps the menu inside the viewport near the right and bottom edges', () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 800 });
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 600 });
    expect(clampMenuPosition(999, 999, 160, 80, 800, 600)).toEqual({ left: 632, top: 512 });
    expect(clampMenuPosition(-20, -10, 160, 80, 800, 600)).toEqual({ left: 8, top: 8 });

    render(
      <ThumbnailContextMenu
        open
        x={999}
        y={999}
        items={[item(), item({ id: 'second', label: '粘贴图片' })]}
        onClose={vi.fn()}
      />,
    );
    const menu = screen.getByRole('menu');
    expect(Number.parseFloat(menu.style.left)).toBeLessThanOrEqual(800 - 168 - 8);
    expect(Number.parseFloat(menu.style.top)).toBeLessThanOrEqual(600 - (2 * 34 + 10) - 8);
  });
});
