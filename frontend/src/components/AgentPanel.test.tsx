import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AgentCommandGroup, AgentMessageView, AgentPanel } from './AgentPanel';
import type { AgentCommandMessage } from '../api/types';
import { DataSourceProvider } from '../app/DataSourceContext';
import { PreviewProvider } from '../app/PreviewContext';
import { createPreviewDataSource } from '../preview/previewSource';
import { useAgentStore } from '../store/agent';

function renderPanel() {
  const source = createPreviewDataSource();
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={client}>
        <PreviewProvider value>
          <MemoryRouter initialEntries={['/project/miku/curate']}>
            <AgentPanel projectName="miku" stage="curate" />
          </MemoryRouter>
        </PreviewProvider>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('AgentPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    useAgentStore.setState({ open: false });
  });

  it('expands on hover, folds tool activity, and reveals the final answer above the composer', async () => {
    const user = userEvent.setup();
    renderPanel();

    const launch = screen.getByRole('button', { name: '打开 Agent 助手' });
    expect(screen.queryByLabelText('Agent 指令')).not.toBeInTheDocument();
    await user.hover(launch);

    const input = await screen.findByLabelText('Agent 指令');
    await user.type(input, '检查这个项目下一步该做什么');
    await user.keyboard('{Control>}{Enter}{/Control}');

    expect(await screen.findByText(/正在调用|Agent 正在思考/)).toBeInTheDocument();
    const summary = await screen.findByRole('region', { name: 'Agent 输出' }, { timeout: 4_000 });
    expect(await screen.findByRole('heading', { name: '工作区检查' })).toBeInTheDocument();
    expect(summary).toHaveTextContent('待审核');
    expect(summary).not.toHaveTextContent('先读取当前项目的阶段和数据集状态');

    expect(screen.queryByText('ldp_list_datasets')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /执行过程/ }));
    expect(await screen.findByText('思考过程')).toBeInTheDocument();
    expect(screen.getByText(/先读取当前项目的阶段和数据集状态/)).toBeInTheDocument();
    expect(await screen.findByText('ldp_list_datasets')).toBeInTheDocument();
    expect(screen.getByLabelText('Agent 指令')).toBeEnabled();
  });

  it('starts a fresh quick conversation from the plus action', async () => {
    const user = userEvent.setup();
    renderPanel();
    await user.hover(screen.getByRole('button', { name: '打开 Agent 助手' }));
    const input = await screen.findByLabelText('Agent 指令');
    await user.type(input, '检查这个项目下一步该做什么');
    await user.keyboard('{Control>}{Enter}{/Control}');
    await screen.findByRole('region', { name: 'Agent 输出' }, { timeout: 4_000 });

    await user.click(screen.getByRole('button', { name: '开始新的快速对话' }));
    await waitFor(() => {
      expect(screen.queryByRole('region', { name: 'Agent 输出' })).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText('Agent 指令')).toHaveValue('');
  });

  it('requires Ctrl+Enter to send instead of sending on Enter alone', async () => {
    const user = userEvent.setup();
    renderPanel();
    await user.hover(screen.getByRole('button', { name: '打开 Agent 助手' }));
    const input = await screen.findByLabelText('Agent 指令');

    await user.type(input, 'draft');
    await user.keyboard('{Enter}');
    expect(input).toHaveValue('draft\n');
    expect(screen.queryByText(/正在调用|Agent 正在思考/)).not.toBeInTheDocument();

    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(await screen.findByText(/正在调用|Agent 正在思考/)).toBeInTheDocument();
  });

  it('folds consecutive command rows behind one expandable summary', async () => {
    const user = userEvent.setup();
    const commands: AgentCommandMessage[] = [
      { id: 'c1', role: 'command', item_id: 'c1', command: 'pwd', status: 'completed', exit_code: 0, ts: 1 },
      { id: 'c2', role: 'command', item_id: 'c2', command: 'ls -la', status: 'completed', exit_code: 0, ts: 2 },
      { id: 'c3', role: 'command', item_id: 'c3', command: 'find . -maxdepth 2', status: 'completed', exit_code: 0, ts: 3 },
    ];
    render(<AgentCommandGroup messages={commands} />);

    const summary = screen.getByText('命令执行').closest('summary');
    const group = summary?.closest('details');
    expect(summary).toBeInTheDocument();
    expect(group).not.toHaveAttribute('open');
    expect(screen.getByText('3 步 · 已完成')).toBeInTheDocument();
    await user.click(summary as HTMLElement);
    expect(group).toHaveAttribute('open');
    expect(screen.getByText('$ pwd')).toBeInTheDocument();
    expect(screen.getByText('$ find . -maxdepth 2')).toBeInTheDocument();
  });

  it('omits the avatar on follow-up assistant segments', () => {
    const message = { id: 'a1', role: 'assistant' as const, text: 'done', ts: 1 };
    const { rerender } = render(
      <AgentMessageView message={message} onOpenSettings={() => undefined} />,
    );
    expect(screen.getByTestId('agent-avatar')).toBeInTheDocument();
    rerender(
      <AgentMessageView message={message} onOpenSettings={() => undefined} showAvatar={false} />,
    );
    expect(screen.queryByTestId('agent-avatar')).not.toBeInTheDocument();
  });
});
