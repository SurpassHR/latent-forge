import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ComponentProps, ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AppShell } from './AppShell';
import { PreviewProvider } from '../app/PreviewContext';
import { DataSourceProvider } from '../app/DataSourceContext';
import type { StudioDataSource } from '../api/source';
import type { RestartServerResult, ServerInfo } from '../api/types';
import { StudioApiError } from '../api/client';
import { createPreviewDataSource } from '../preview/previewSource';
import { StudioProvider } from '@xmsthc/studio-ui';
import { appLabels } from '../app/uiLabels';
import {
  RESTART_POLL_INTERVAL_MS,
  RESTART_WAIT_TIMEOUT_MS,
  reloadPage,
  serverProcessChanged,
} from './serverRestart';

vi.mock('./serverRestart', async () => {
  const actual = await vi.importActual<typeof import('./serverRestart')>('./serverRestart');
  return { ...actual, reloadPage: vi.fn() };
});

const freshInfo: ServerInfo = {
  version: '0.16.0',
  pid: 4242,
  started_at: 1000,
  uptime_seconds: 300,
};

const staleInfo: ServerInfo = { ...freshInfo, stale: true };

function makeSource(
  version: ServerInfo = freshInfo,
  overrides: Partial<StudioDataSource> = {},
): StudioDataSource {
  return {
    getVersion: vi.fn(async () => version),
    restartServer: vi.fn(async () => ({ ok: true, restarting: true })),
    ...overrides,
  } as unknown as StudioDataSource;
}

function withProviders(
  node: ReactNode,
  source: StudioDataSource,
  { preview = false, route = '/' }: { preview?: boolean; route?: string } = {},
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return (
    <QueryClientProvider client={client}>
      <PreviewProvider value={preview}>
        <MemoryRouter initialEntries={[route]}>
          <StudioProvider labels={appLabels}>
            <DataSourceProvider source={source}>{node}</DataSourceProvider>
          </StudioProvider>
        </MemoryRouter>
      </PreviewProvider>
    </QueryClientProvider>
  );
}

function renderShell(
  source: StudioDataSource,
  props: Partial<ComponentProps<typeof AppShell>> = {},
  options: { preview?: boolean; route?: string } = {},
) {
  return render(
    withProviders(
      <AppShell activeStage="library" serverOnline onNavigate={vi.fn()} {...props}>
        <div>项目内容</div>
      </AppShell>,
      source,
      options,
    ),
  );
}

async function revealStale(source: StudioDataSource, options: { preview?: boolean; route?: string } = {}) {
  const view = renderShell(source, {}, options);
  expect(await screen.findByText('代码已更新 · 需重启')).toBeInTheDocument();
  return view;
}

function deferredRestart() {
  let resolve!: (value: RestartServerResult) => void;
  const promise = new Promise<RestartServerResult>((done) => { resolve = done; });
  return { promise, resolve };
}

async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe('AppShell', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.mocked(reloadPage).mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('shows which server process is answering', async () => {
    renderShell(makeSource());
    expect(await screen.findByText(/服务运行中 · 5 分钟/)).toBeInTheDocument();
  });

  it('keeps global sections in the rail and puts stage settings inside the page', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    renderShell(makeSource(), {
      projectName: 'miku',
      onNavigate,
      inspectorTitle: '审核检查器',
      inspector: <div>检查器内容</div>,
    });

    expect(screen.getByText('数据集库')).toBeInTheDocument();
    expect(screen.getByText('采集')).toBeInTheDocument();
    expect(screen.getByText('训练队列')).toBeInTheDocument();
    expect(screen.getByText('工作流')).toBeInTheDocument();
    expect(screen.queryByText('审核与裁剪')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '返回上一页' })).toBeInTheDocument();
    expect(screen.getByText('检查器内容')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /审核检查器/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '返回上一页' }));
    expect(onNavigate).toHaveBeenCalledWith('library');
  });

  it('marks the preview mode visibly', () => {
    renderShell(makeSource(), { inspectorTitle: '数据集生产台', inspector: <div /> }, { preview: true });
    expect(screen.getByText('设计预览')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '退出预览' })).toBeInTheDocument();
  });

  it('opens global settings without a separate provider header button', async () => {
    const user = userEvent.setup();
    renderShell(makeSource());

    expect(screen.queryByRole('button', { name: 'Provider 与模型设置' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '工作台设置' }));
    expect(screen.getByRole('dialog', { name: '工作台设置' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Pi Agent' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: '辅助模型' })).toBeInTheDocument();
  });

  it('shows a restart button next to the stale status and keeps the status tooltip', async () => {
    await revealStale(makeSource(staleInfo));
    const status = screen.getByText('代码已更新 · 需重启');
    expect(status).toHaveAttribute('title', expect.stringContaining('源码比进程新'));
    const button = screen.getByRole('button', { name: '重启服务' });
    expect(button).toHaveAttribute('title', '重启 Web 服务以加载最新代码');
    expect(button).toBeEnabled();
  });

  it('hides the restart button when the server is current', async () => {
    renderShell(makeSource(freshInfo));
    expect(await screen.findByText(/服务运行中/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '重启服务' })).not.toBeInTheDocument();
  });

  it('hides the restart button in hot-reload mode', async () => {
    await revealStale(makeSource({ ...staleInfo, reload: true }));
    expect(screen.queryByRole('button', { name: '重启服务' })).not.toBeInTheDocument();
  });

  it('hides the restart button in preview provider and preview routes', async () => {
    const first = await revealStale(makeSource(staleInfo), { preview: true });
    expect(screen.queryByRole('button', { name: '重启服务' })).not.toBeInTheDocument();
    first.unmount();

    await revealStale(makeSource(staleInfo), { route: '/preview/library' });
    expect(screen.queryByRole('button', { name: '重启服务' })).not.toBeInTheDocument();
  });

  it('enters loading, waits for a new pid, and reloads exactly once', async () => {
    let stage: 'initial' | 'offline' | 'restarted' = 'initial';
    const getVersion = vi.fn(async () => {
      if (stage === 'offline') throw new Error('connection refused');
      if (stage === 'restarted') return { ...freshInfo, pid: 5151, started_at: 2000, stale: false };
      return staleInfo;
    });
    const pending = deferredRestart();
    const restartServer = vi.fn(() => pending.promise);
    await revealStale(makeSource(staleInfo, { getVersion, restartServer }));

    vi.useFakeTimers();
    fireEvent.click(screen.getByRole('button', { name: '重启服务' }));
    expect(restartServer).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: '正在重启服务' })).toBeDisabled();
    expect(screen.getByText('重启中…')).toBeInTheDocument();

    stage = 'offline';
    await act(async () => {
      pending.resolve({ ok: true, restarting: true });
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESTART_POLL_INTERVAL_MS);
    });
    expect(reloadPage).not.toHaveBeenCalled();

    stage = 'restarted';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESTART_POLL_INTERVAL_MS);
    });
    expect(reloadPage).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESTART_WAIT_TIMEOUT_MS);
    });
    expect(reloadPage).toHaveBeenCalledTimes(1);
  });

  it('shows a 409 error and re-enables the button', async () => {
    const restartServer = vi.fn().mockRejectedValue(new StudioApiError(
      '还有 2 个活跃 Studio 任务（running 2 个），重启会中断它们。',
      409,
      { code: 'active_jobs', active_jobs: 2 },
    ));
    await revealStale(makeSource(staleInfo, { restartServer }));

    fireEvent.click(screen.getByRole('button', { name: '重启服务' }));
    expect(await screen.findByText(/还有 2 个活跃 Studio 任务/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重启服务' })).toBeEnabled();
    expect(reloadPage).not.toHaveBeenCalled();
  });

  it('times out cleanly after repeated connection failures and allows retry', async () => {
    let offline = false;
    const getVersion = vi.fn(async () => {
      if (offline) throw new Error('connection refused');
      return staleInfo;
    });
    const restartServer = vi.fn(async () => ({ ok: true, restarting: true }));
    await revealStale(makeSource(staleInfo, { getVersion, restartServer }));

    vi.useFakeTimers();
    offline = true;
    fireEvent.click(screen.getByRole('button', { name: '重启服务' }));
    await flushMicrotasks();
    expect(screen.getByRole('button', { name: '正在重启服务' })).toBeDisabled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESTART_WAIT_TIMEOUT_MS + RESTART_POLL_INTERVAL_MS);
    });
    expect(screen.getByText(/等待新服务启动超时/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重启服务' })).toBeEnabled();
    expect(reloadPage).not.toHaveBeenCalled();

    const callsAtTimeout = getVersion.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESTART_WAIT_TIMEOUT_MS);
    });
    expect(getVersion).toHaveBeenCalledTimes(callsAtTimeout);
    expect(reloadPage).not.toHaveBeenCalled();
  });

  it('cleans up polling timers when unmounted', async () => {
    const getVersion = vi.fn(async () => staleInfo);
    const restartServer = vi.fn(async () => ({ ok: true, restarting: true }));
    const view = await revealStale(makeSource(staleInfo, { getVersion, restartServer }));

    vi.useFakeTimers();
    fireEvent.click(screen.getByRole('button', { name: '重启服务' }));
    await flushMicrotasks();
    const callsBeforeUnmount = getVersion.mock.calls.length;
    await act(async () => {
      view.unmount();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RESTART_WAIT_TIMEOUT_MS + RESTART_POLL_INTERVAL_MS);
    });
    expect(getVersion).toHaveBeenCalledTimes(callsBeforeUnmount);
    expect(reloadPage).not.toHaveBeenCalled();
  });

  it('never lets the preview data source restart the real service', async () => {
    await expect(createPreviewDataSource().restartServer()).rejects.toThrow('设计预览模式下不能重启服务');
  });

  it('detects a changed pid or start time from the version response', () => {
    expect(serverProcessChanged({ pid: 1, started_at: 100 }, { pid: 2, started_at: 100 })).toBe(true);
    expect(serverProcessChanged({ pid: 1, started_at: 100 }, { pid: 1, started_at: 200 })).toBe(true);
    expect(serverProcessChanged({ pid: 1, started_at: 100 }, { pid: 1, started_at: 100 })).toBe(false);
  });
});
