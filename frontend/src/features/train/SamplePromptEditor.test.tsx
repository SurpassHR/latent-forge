import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SamplePromptEditor } from './SamplePromptEditor';
import { appendPrompts, parsePrompts } from './samplePromptText';

function Harness({ initial = 'miku, portrait', generated = ['miku, night street'] }: {
  initial?: string;
  generated?: string[];
}) {
  const [value, setValue] = useState(initial);
  return (
    <SamplePromptEditor
      value={value}
      onChange={setValue}
      onGenerate={() => setValue((current) => appendPrompts(current, generated))}
    />
  );
}

describe('SamplePromptEditor', () => {
  it('edits multiple prompts, one per line', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const textarea = screen.getByRole('textbox', { name: '采样 prompts' });
    expect(textarea).toHaveValue('miku, portrait');
    expect(screen.getByText('1 条')).toBeInTheDocument();

    await user.type(textarea, '{enter}miku, night street');
    expect(screen.getByText('2 条')).toBeInTheDocument();
    expect(parsePrompts((textarea as HTMLTextAreaElement).value)).toEqual([
      'miku, portrait', 'miku, night street',
    ]);
  });

  it('appends AI prompts without duplicating existing lines', async () => {
    const user = userEvent.setup();
    render(<Harness generated={['miku, portrait', 'miku, night street']} />);
    await user.click(screen.getByRole('button', { name: /AI 生成/ }));
    expect(screen.getByRole('textbox', { name: '采样 prompts' })).toHaveValue(
      'miku, portrait\nmiku, night street',
    );
    expect(screen.getByText('2 条')).toBeInTheDocument();
  });

  it('shows an inline error with a settings entry', async () => {
    const user = userEvent.setup();
    const openSettings = vi.fn();
    render(
      <SamplePromptEditor
        value=""
        onChange={() => undefined}
        onGenerate={() => undefined}
        error="还没有选择生成用的模型"
        onOpenSettings={openSettings}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('还没有选择生成用的模型');
    await user.click(screen.getByRole('button', { name: '打开设置' }));
    expect(openSettings).toHaveBeenCalledOnce();
  });

  it('clears the editor', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole('button', { name: '清空' }));
    expect(screen.getByRole('textbox', { name: '采样 prompts' })).toHaveValue('');
    expect(screen.getByText('0 条')).toBeInTheDocument();
  });
});
