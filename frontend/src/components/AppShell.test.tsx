import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AppShell } from './AppShell';
import { PreviewProvider } from '../app/PreviewContext';
import { StudioProvider } from '@xmsthc/studio-ui';
import { appLabels } from '../app/uiLabels';

function withProviders(node: ReactNode) {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
      <PreviewProvider value>
        <MemoryRouter>
          <StudioProvider labels={appLabels}>{node}</StudioProvider>
        </MemoryRouter>
      </PreviewProvider>
    </QueryClientProvider>
  );
}

describe('AppShell', () => {
  beforeEach(() => localStorage.clear());

  it('keeps only the global sections in the rail and toggles the inspector', async () => {
    const user = userEvent.setup();
    render(
      withProviders(
        <AppShell
          activeStage="library"
          projectName="miku"
          serverOnline
          onNavigate={vi.fn()}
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
    expect(screen.getByText('检查器内容')).toBeInTheDocument();

    await user.click(within(screen.getByRole('complementary', { name: '审核检查器' })).getByRole('button', { name: '收起检查器' }));
    expect(screen.queryByText('检查器内容')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '显示设置' }));
    expect(screen.getByText('检查器内容')).toBeInTheDocument();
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
});
