import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AppShell } from './AppShell';
import { PreviewProvider } from '../app/PreviewContext';
import { DataSourceProvider } from '../app/DataSourceContext';
import type { StudioDataSource } from '../api/source';
import { StudioProvider } from '@xmsthc/studio-ui';
import { appLabels } from '../app/uiLabels';

const stubSource = {
  getVersion: async () => ({ version: '0.16.0', pid: 4242, uptime_seconds: 300 }),
} as unknown as StudioDataSource;

function withProviders(node: ReactNode) {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
      <PreviewProvider value>
        <MemoryRouter>
          <StudioProvider labels={appLabels}>
            <DataSourceProvider source={stubSource}>{node}</DataSourceProvider>
          </StudioProvider>
        </MemoryRouter>
      </PreviewProvider>
    </QueryClientProvider>
  );
}

describe('AppShell', () => {
  beforeEach(() => localStorage.clear());

  it('shows which server process is answering', async () => {
    render(
      withProviders(
        <AppShell activeStage="library" serverOnline onNavigate={vi.fn()}>
          <div>项目内容</div>
        </AppShell>,
      ),
    );
    expect(await screen.findByText(/服务运行中 · 5 分钟/)).toBeInTheDocument();
  });

  it('keeps global sections in the rail and puts stage settings inside the page', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    render(
      withProviders(
        <AppShell
          activeStage="library"
          projectName="miku"
          serverOnline
          onNavigate={onNavigate}
          inspectorTitle="审核检查器"
          inspector={<div>检查器内容</div>}
        >
          <div>项目内容</div>
        </AppShell>
      ),
    );

    expect(screen.getByText('数据集库')).toBeInTheDocument();
    expect(screen.getByText('采集')).toBeInTheDocument();
    expect(screen.getByText('训练队列')).toBeInTheDocument();
    expect(screen.getByText('工作流')).toBeInTheDocument();
    expect(screen.queryByText('审核与裁剪')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '返回上一页' })).toBeInTheDocument();
    expect(screen.queryByText('检查器内容')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /审核检查器/ }));
    expect(screen.getByText('检查器内容')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /审核检查器/ }));
    expect(screen.queryByText('检查器内容')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '返回上一页' }));
    expect(onNavigate).toHaveBeenCalledWith('library');
  });

  it('marks the preview mode visibly', () => {
    render(
      withProviders(
        <AppShell
          activeStage="library"
          serverOnline
          onNavigate={vi.fn()}
          inspectorTitle="数据集生产台"
          inspector={<div />}
        >
          <div />
        </AppShell>
      ),
    );
    expect(screen.getByText('设计预览')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '退出预览' })).toBeInTheDocument();
  });

  it('opens global settings without a separate provider header button', async () => {
    const user = userEvent.setup();
    render(
      withProviders(
        <AppShell activeStage="library" serverOnline onNavigate={vi.fn()}>
          <div />
        </AppShell>
      ),
    );

    expect(screen.queryByRole('button', { name: 'Provider 与模型设置' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '工作台设置' }));
    expect(screen.getByRole('dialog', { name: '工作台设置' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Provider & Models' })).toBeInTheDocument();
  });
});
