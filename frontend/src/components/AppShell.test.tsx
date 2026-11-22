import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppShell } from './AppShell';
import { PreviewProvider } from '../app/PreviewContext';
import { useStudioStore } from '../store/studio';

describe('AppShell', () => {
  beforeEach(() => {
    useStudioStore.setState({ inspectorOpen: true, inspectorPinned: false, selection: [] });
  });

  it('keeps only the global sections in the rail and toggles the inspector', async () => {
    const user = userEvent.setup();
    render(
      <PreviewProvider value>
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
      </PreviewProvider>,
    );

    expect(screen.getByText('数据集库')).toBeInTheDocument();
    expect(screen.getByText('采集')).toBeInTheDocument();
    expect(screen.getByText('训练队列')).toBeInTheDocument();
    expect(screen.queryByText('审核与裁剪')).not.toBeInTheDocument();
    expect(screen.getByText('检查器内容')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '收起检查器' }));
    expect(screen.queryByText('检查器内容')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '显示设置' }));
    expect(screen.getByText('检查器内容')).toBeInTheDocument();
  });

  it('marks the preview mode visibly', () => {
    render(
      <PreviewProvider value>
        <AppShell
          activeStage="library"
          serverOnline
          onNavigate={vi.fn()}
          inspectorTitle="数据集生产台"
          inspector={<div />}
        >
          <div />
        </AppShell>
      </PreviewProvider>,
    );
    expect(screen.getByText('设计预览')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '退出预览' })).toBeInTheDocument();
  });
});
