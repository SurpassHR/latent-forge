import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ModalRuntimeCard } from './ModalRuntimeCard';
import type { ModalRuntimeStatus } from '../api/types';

function status(overrides: Partial<ModalRuntimeStatus> = {}): ModalRuntimeStatus {
  return {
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
    profile: '',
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
    ...overrides,
  };
}

describe('ModalRuntimeCard', () => {
  it('offers configuration and launch when Modal is stopped', async () => {
    const user = userEvent.setup();
    const onStart = vi.fn();
    const onConfigure = vi.fn();
    render(<ModalRuntimeCard status={status()} onConfigure={onConfigure} onStart={onStart} onStop={vi.fn()} />);

    expect(screen.getByText('已停止')).toBeInTheDocument();
    expect(screen.getByText(/训练全部结束后自动停止/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /启动 Modal/ }));
    await user.click(screen.getByRole('button', { name: 'Modal 配置（可选）' }));
    expect(onStart).toHaveBeenCalledOnce();
    expect(onConfigure).toHaveBeenCalledOnce();
  });

  it('shows the Fizgig link and release action when running', async () => {
    const user = userEvent.setup();
    const onStop = vi.fn();
    render(
      <ModalRuntimeCard
        status={status({ phase: 'ready', owned: true, detail: 'Fizgig 已就绪 · NVIDIA L4' })}
        onConfigure={vi.fn()}
        onStart={vi.fn()}
        onStop={onStop}
      />,
    );

    expect(screen.getByText('已就绪')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /打开 Fizgig/ })).toHaveAttribute(
      'href',
      'https://demo--modal-fizgig-fizgigui-ui.us-east.modal.run',
    );
    await user.click(screen.getByRole('button', { name: /停止并释放/ }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  it('shows launch progress and keeps logs out of the main status', () => {
    render(
      <ModalRuntimeCard
        status={status({
          phase: 'starting_fizgig',
          detail: '正在启动 Fizgig GPU 容器',
          logs: ['Created web endpoint', 'Waiting for Fizgig'],
        })}
        onConfigure={vi.fn()}
        onStart={vi.fn()}
        onStop={vi.fn()}
      />,
    );
    expect(screen.getByText('Fizgig 启动中')).toBeInTheDocument();
    expect(screen.getByText('正在启动 Fizgig GPU 容器')).toBeInTheDocument();
    expect(screen.getByText(/2 行启动日志/)).toBeInTheDocument();
  });
});
