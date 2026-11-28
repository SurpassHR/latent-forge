import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ModalRuntimeModal } from './ModalRuntimeModal';
import type { ModalRuntimeInput, ModalRuntimeStatus } from '../api/types';

const initial: ModalRuntimeStatus = {
  phase: 'stopped',
  detail: 'Modal 应用未启动',
  error: '',
  owned: false,
  logs: [],
  project_dir: '/projects/modal-fizgig',
  app_file: 'app.py',
  app_file_resolved: '/projects/modal-fizgig/app.py',
  cli_path: '',
  cli_resolved: '/projects/modal-fizgig/.venv/bin/modal',
  cli_found: true,
  project_exists: true,
  app_file_exists: true,
  configured: true,
  app_name: 'modal-fizgig',
  profile: 'work',
  environment: '',
  gpu: 'L4->A10G',
  min_containers: 1,
  scaledown_seconds: 3600,
  prefetch_models: false,
  auto_proxy_token: true,
  auto_stop: true,
  auto_stopped: false,
  auto_stop_wait: null,
  stop_grace_seconds: 90,
  startup_timeout_seconds: 1200,
  fizgig_url: 'https://demo--modal-fizgig-fizgigui-ui.us-east.modal.run',
  has_proxy_token: true,
  queue: { jobs: 0, busy: false, pending_approval: 0, queued: 0 },
};

describe('ModalRuntimeModal', () => {
  it('saves launch, resource release and token settings', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn(async (_input: ModalRuntimeInput) => ({ ...initial, app_name: 'next-fizgig' }));
    render(<ModalRuntimeModal open initial={initial} onClose={vi.fn()} onSave={onSave} />);

    await user.clear(screen.getByLabelText('Modal App 名'));
    await user.type(screen.getByLabelText('Modal App 名'), 'next-fizgig');
    await user.selectOptions(screen.getByLabelText('Modal 保活容器'), '0');
    await user.type(screen.getByLabelText('Modal 代理令牌'), 'wk-new.ws-secret');
    await user.click(screen.getByRole('button', { name: '保存启动配置' }));

    await waitFor(() => expect(onSave).toHaveBeenCalledOnce());
    const input = onSave.mock.calls[0][0];
    expect(input.app_name).toBe('next-fizgig');
    expect(input.min_containers).toBe(0);
    expect(input.proxy_token).toBe('wk-new.ws-secret');
    expect(input.fizgig_url).toContain('modal.run');
  });
});
