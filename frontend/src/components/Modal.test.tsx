import { describe, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Modal } from './Modal';

function FormModal() {
  const [value, setValue] = useState('');
  return (
    <Modal open title="编辑" onClose={vi.fn()} footer={<button type="button">保存</button>}>
      <label>
        名称
        <input aria-label="名称" value={value} onChange={(event) => setValue(event.target.value)} />
      </label>
    </Modal>
  );
}

describe('Modal', () => {
  it('keeps input focus while its parent rerenders on every keystroke', async () => {
    const user = userEvent.setup();
    render(<FormModal />);
    const input = screen.getByLabelText('名称');
    await user.click(input);
    await user.keyboard('provider-name');
    expect(input).toHaveValue('provider-name');
    expect(input).toHaveFocus();
  });
});
