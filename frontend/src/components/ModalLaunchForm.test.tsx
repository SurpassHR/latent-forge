import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ModalLaunchForm } from './ModalLaunchForm';
import type { ModalInstance, ModalInstanceInput } from '../api/types';

const initial: ModalInstance = {
  id: 'modal-1',
  name: 'Modal L4',
  project_dir: '/projects/modal-fizgig',
  app_file: 'app.py',
  cli_path: '',
  app_name: 'modal-fizgig',
  profile: 'work',
  environment: '',
  gpu: 'L4->A10G',
  min_containers: 1,
  scaledown_seconds: 3600,
  prefetch_models: false,
  auto_proxy_token: true,
  auto_stop: true,
  stop_grace_seconds: 90,
  startup_timeout_seconds: 1200,
  created: 1_700_000_000,
  updated: 1_700_000_000,
};

describe('ModalLaunchForm', () => {
  it('saves the launch and resource release settings of one instance', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn(async (_input: ModalInstanceInput): Promise<void> => undefined);
    render(<ModalLaunchForm initial={initial} onSave={onSave} />);

    await user.clear(screen.getByLabelText('Modal App 名'));
    await user.type(screen.getByLabelText('Modal App 名'), 'next-fizgig');
    await user.selectOptions(screen.getByLabelText('Modal 保活容器'), '0');
    await user.click(screen.getByRole('button', { name: '保存启动配置' }));

    await waitFor(() => expect(onSave).toHaveBeenCalledOnce());
    const input = onSave.mock.calls[0][0];
    expect(input.project_dir).toBe('/projects/modal-fizgig');
    expect(input.app_name).toBe('next-fizgig');
    expect(input.min_containers).toBe(0);
    expect(input.auto_proxy_token).toBe(true);
    expect(input.auto_stop).toBe(true);
    expect(input.name).toBeUndefined();
    await waitFor(() => expect(screen.getByText('启动配置已保存')).toBeVisible());
  });

  it('renders the path warning it is given', () => {
    const onSave = vi.fn(async (_input: ModalInstanceInput): Promise<void> => undefined);
    render(<ModalLaunchForm initial={initial} warning="当前路径尚未通过检查：项目目录不存在 / 找不到 Modal CLI" onSave={onSave} />);
    expect(screen.getByText(/当前路径尚未通过检查：项目目录不存在/)).toBeVisible();
  });

  it('keeps the edited values when the server sends the same config again', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn(async (_input: ModalInstanceInput): Promise<void> => undefined);
    const { rerender } = render(<ModalLaunchForm initial={initial} onSave={onSave} />);

    await user.clear(screen.getByLabelText('Modal App 名'));
    await user.type(screen.getByLabelText('Modal App 名'), 'typing');
    rerender(<ModalLaunchForm initial={{ ...initial }} onSave={onSave} />);

    expect(screen.getByLabelText('Modal App 名')).toHaveValue('typing');
  });
});
