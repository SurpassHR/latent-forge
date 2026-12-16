import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { collectSeriesOptions, SeriesField, SERIES_MAX_LENGTH, seriesNameError } from './SeriesField';

function Harness({
  initialValue = '',
  options = ['Zeta', 'Alpha', ' Miku ', 'Alpha'],
  disabled = false,
  hint,
}: {
  initialValue?: string;
  options?: string[];
  disabled?: boolean;
  hint?: string;
}) {
  const [value, setValue] = useState(initialValue);
  return (
    <>
      <SeriesField value={value} onChange={setValue} options={options} disabled={disabled} hint={hint} />
      <output data-testid="series-value">{value}</output>
      <button type="button">外部按钮</button>
    </>
  );
}

describe('series helpers', () => {
  it('trims, deduplicates and sorts existing series options', () => {
    expect(collectSeriesOptions([
      { series: ' Zeta ' },
      { series: 'Alpha' },
      { series: 'Alpha' },
      { series: '  ' },
      {},
    ])).toEqual(['Alpha', 'Zeta']);
  });

  it('validates empty, control character, long and path-like names', () => {
    expect(seriesNameError('  Miku  ')).toBe('');
    expect(seriesNameError('')).toBe('');
    expect(seriesNameError('a'.repeat(SERIES_MAX_LENGTH))).toBe('');
    expect(seriesNameError('a'.repeat(SERIES_MAX_LENGTH + 1))).toContain(`最多 ${SERIES_MAX_LENGTH} 个字符`);
    expect(seriesNameError('bad/name')).toBe('系列名称不能包含 /、\\ 或 ..');
    expect(seriesNameError('bad\\name')).toBe('系列名称不能包含 /、\\ 或 ..');
    expect(seriesNameError('bad..name')).toBe('系列名称不能包含 /、\\ 或 ..');
    expect(seriesNameError('bad\nname')).toBe('系列名称不能包含换行或控制字符');
    expect(seriesNameError('bad\u0001name')).toBe('系列名称不能包含换行或控制字符');
  });
});

describe('SeriesField', () => {
  it('opens a custom listbox with clear, deduplicated sorted options and the current selection', async () => {
    const user = userEvent.setup();
    render(<Harness initialValue="Miku" />);

    const input = screen.getByRole('combobox', { name: '系列' });
    expect(input).toHaveAttribute('aria-expanded', 'false');
    expect(document.querySelector('datalist')).toBeNull();

    await user.click(input);

    expect(input).toHaveAttribute('aria-expanded', 'true');
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    expect(input).toHaveAttribute('aria-controls', listbox.id);
    expect(within(listbox).getByRole('option', { name: '未分组' })).toHaveAttribute('aria-selected', 'false');
    expect(within(listbox).getAllByRole('option', { name: 'Alpha' })).toHaveLength(1);
    const existing = within(listbox).getAllByRole('option').slice(1);
    expect(existing.map((option) => option.textContent)).toEqual(['Alpha', 'Miku', 'Zeta']);
    const selected = within(listbox).getByRole('option', { name: 'Miku' });
    expect(selected).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', selected.id);
  });

  it('selects an existing option, restores focus and closes the listbox', async () => {
    const user = userEvent.setup();
    render(<Harness initialValue="Alpha" />);

    const input = screen.getByRole('combobox', { name: '系列' });
    await user.click(input);
    await user.click(within(await screen.findByRole('listbox', { name: '系列选项' })).getByRole('option', { name: 'Miku' }));

    expect(input).toHaveValue('Miku');
    expect(screen.getByTestId('series-value')).toHaveTextContent('Miku');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(input).toHaveFocus();
  });

  it('accepts a trimmed new series name with Enter and clears the series to ungrouped', async () => {
    const user = userEvent.setup();
    render(<Harness initialValue="" options={['Miku']} />);

    const input = screen.getByRole('combobox', { name: '系列' });
    await user.type(input, '  New Series  ');
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    expect(within(listbox).getByRole('option', { name: '使用新名称「New Series」' })).toBeInTheDocument();
    await user.keyboard('{Enter}');

    expect(input).toHaveValue('New Series');
    expect(screen.getByTestId('series-value')).toHaveTextContent('New Series');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

    await user.click(input);
    await user.click(within(await screen.findByRole('listbox', { name: '系列选项' })).getByRole('option', { name: '未分组' }));
    expect(input).toHaveValue('');
    expect(screen.getByTestId('series-value')).toHaveTextContent('');
  });

  it('supports ArrowUp, ArrowDown, Enter, Escape, Tab and outside click dismissal', async () => {
    const user = userEvent.setup();
    render(<Harness initialValue="" options={['Alpha', 'Miku']} />);

    const input = screen.getByRole('combobox', { name: '系列' });
    await user.tab();
    expect(input).toHaveFocus();

    await user.keyboard('{ArrowDown}');
    let listbox = await screen.findByRole('listbox', { name: '系列选项' });
    expect(input).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: '未分组' }).id);

    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowUp}');
    expect(input).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: 'Alpha' }).id);
    await user.keyboard('{Enter}');
    expect(input).toHaveValue('Alpha');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

    await user.keyboard('{ArrowUp}');
    listbox = await screen.findByRole('listbox', { name: '系列选项' });
    expect(input).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: 'Alpha' }).id);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(input).toHaveFocus();

    await user.keyboard('{ArrowDown}');
    expect(await screen.findByRole('listbox', { name: '系列选项' })).toBeInTheDocument();
    await user.tab();
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '外部按钮' })).toHaveFocus();

    await user.click(input);
    expect(await screen.findByRole('listbox', { name: '系列选项' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '外部按钮' }));
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('shows validation errors, omits the create option and stays disabled when requested', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<Harness initialValue="" options={['Miku']} hint="系列提示" />);
    const input = screen.getByRole('combobox', { name: '系列' });
    const hint = screen.getByText('系列提示');
    expect(input).toHaveAttribute('aria-describedby', expect.stringContaining(hint.id));

    fireEvent.change(input, { target: { value: 'bad/../name' } });
    const error = await screen.findByText('系列名称不能包含 /、\\ 或 ..');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAttribute('aria-describedby', expect.stringContaining(error.id));
    expect(screen.queryByRole('option', { name: /使用新名称/ })).not.toBeInTheDocument();

    fireEvent.change(input, { target: { value: `bad\u0001name` } });
    expect(await screen.findByText('系列名称不能包含换行或控制字符')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'a'.repeat(SERIES_MAX_LENGTH + 1) } });
    expect(await screen.findByText(`系列名称最多 ${SERIES_MAX_LENGTH} 个字符`)).toBeInTheDocument();
    unmount();

    render(<Harness initialValue="Miku" disabled />);
    const disabledInput = screen.getByRole('combobox', { name: '系列' });
    expect(disabledInput).toBeDisabled();
    expect(screen.getByRole('button', { name: '展开系列选项' })).toBeDisabled();
    await user.click(disabledInput);
    await user.keyboard('{ArrowDown}');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('anchors below the control, clamps horizontally and flips above when the viewport is short', async () => {
    const user = userEvent.setup();
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const { container } = render(<Harness options={['Alpha', 'Miku', 'Zeta']} />);
    const input = screen.getByRole('combobox', { name: '系列' });
    const control = input.parentElement!;
    const rect = (overrides: Partial<DOMRect>): DOMRect => ({
      x: 0, y: 0, width: 160, height: 34, left: 0, top: 0, right: 160, bottom: 34,
      toJSON: () => ({}),
      ...overrides,
    } as DOMRect);

    control.getBoundingClientRect = () => rect({
      left: viewportWidth - 20,
      right: viewportWidth + 140,
      width: 160,
      top: 100,
      bottom: 134,
    });
    await user.click(input);
    let menu = await screen.findByRole('listbox', { name: '系列选项' });
    expect(menu.style.width).toBe('160px');
    expect(menu.style.left).toBe(`${viewportWidth - 160 - 8}px`);
    expect(menu.style.top).toBe('138px');
    expect(menu.style.maxHeight).toBe(`${Math.min(320, viewportHeight - 134 - 4 - 8)}px`);
    await user.keyboard('{Escape}');

    control.getBoundingClientRect = () => rect({
      left: 80,
      right: 240,
      width: 160,
      top: viewportHeight - 40,
      bottom: viewportHeight - 6,
    });
    await user.click(input);
    menu = await screen.findByRole('listbox', { name: '系列选项' });
    expect(menu.style.top).toBe('');
    expect(menu.style.bottom).toBe('44px');
    expect(menu.style.maxHeight).toBe(`${Math.min(320, viewportHeight - 52)}px`);
    expect(container.querySelector('datalist')).toBeNull();
  });
});
