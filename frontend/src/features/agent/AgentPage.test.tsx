import { beforeEach, describe, expect, it } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { AgentPage, firstActivityKeys, groupAgentTranscript } from './AgentPage';
import type { AgentMessage } from '../../api/types';
import { ApiLayout } from '../../app/ApiLayout';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}</output>;
}

function TestLayout() {
  return (
    <>
      <ApiLayout />
      <LocationProbe />
    </>
  );
}

function withProviders(node: ReactNode, path = '/agent', source = createPreviewDataSource()) {
  return (
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={[path]}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route element={<TestLayout />}>
                <Route path="/agent" element={node} />
                <Route path="/agent/:sessionId" element={node} />
              </Route>
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>
  );
}

describe('AgentPage', () => {
  beforeEach(() => localStorage.clear());

  it('uses the floating composer as the only page input', async () => {
    const user = userEvent.setup();
    render(withProviders(<AgentPage />));

    expect(await screen.findByRole('heading', { level: 1, name: 'Agent 对话' })).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Agent 对话输入' })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole('textbox', { name: 'Agent 指令' })).toBeEnabled();
    }, { timeout: 5_000 });

    const saved = await screen.findByRole('button', { name: /检查工作区状态/ });
    await user.click(saved);

    expect(await screen.findByRole('heading', { level: 2, name: '检查工作区状态' })).toBeInTheDocument();
    const transcript = screen.getByRole('region', { name: 'Agent 对话内容' });
    expect(within(transcript).getByText('当前有 1 个项目待审核，建议先处理审核批次。')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Agent 指令' })).toBeEnabled();
    expect(screen.queryByRole('region', { name: 'Agent 输出' })).not.toBeInTheDocument();
  });

  it('creates a new conversation from the floating composer on the blank route', async () => {
    const user = userEvent.setup();
    render(withProviders(<AgentPage />));

    await user.click(await screen.findByRole('button', { name: '新对话' }));
    const input = await screen.findByRole('textbox', { name: 'Agent 指令' }, { timeout: 5_000 });
    await user.type(input, '检查这个项目下一步该做什么{enter}');

    await waitFor(() => {
      expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent\/preview-agent-/);
    });
    const transcript = await screen.findByRole('region', { name: 'Agent 对话内容' });
    expect(within(transcript).getByText('检查这个项目下一步该做什么')).toBeInTheDocument();
  });

  it('shows MCP capabilities for /? without sending a model turn', async () => {
    const user = userEvent.setup();
    render(withProviders(<AgentPage />));

    await user.click(await screen.findByRole('button', { name: '新对话' }));
    const input = await screen.findByRole('textbox', { name: 'Agent 指令' }, { timeout: 5_000 });
    await user.type(input, '/?');
    const panel = await screen.findByRole('region', { name: 'MCP 能力' });
    expect(within(panel).getByText('ldp_list_datasets')).toBeInTheDocument();
    expect(within(panel).getByText('studio_create_job')).toBeInTheDocument();
    expect(input).toHaveValue('/?');

    await user.keyboard('{Enter}');
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/);
    expect(screen.getByRole('region', { name: 'MCP 能力' })).toBeInTheDocument();
  });

  it('resets an open conversation back to the blank route', async () => {
    const user = userEvent.setup();
    render(withProviders(<AgentPage />, '/agent/preview-agent-saved'));

    await screen.findByRole('heading', { level: 2, name: '检查工作区状态' });
    await user.click(screen.getByRole('button', { name: '新对话' }));

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/));
    expect(await screen.findByRole('heading', { level: 2, name: '把临时任务变成持久对话' })).toBeInTheDocument();
    expect(await screen.findByRole('textbox', { name: 'Agent 指令' })).toBeEnabled();
  });

  it('opens the latest saved conversation when entering the agent page', async () => {
    render(withProviders(<AgentPage />));

    await waitFor(() => {
      expect(screen.getByTestId('location')).toHaveTextContent('/agent/preview-agent-saved');
    });
    expect(await screen.findByRole('heading', { level: 2, name: '检查工作区状态' })).toBeInTheDocument();
  });

  it('disables the floating composer for a history-only conversation', async () => {
    const base = createPreviewDataSource();
    const getSession = base.getAgentSession.bind(base);
    base.getAgentSession = async (sessionId: string) => ({
      ...await getSession(sessionId),
      context_available: false,
    });
    render(withProviders(<AgentPage />, '/agent/preview-agent-saved', base));

    expect(await screen.findByText(/没有 Pi 运行时快照/)).toBeInTheDocument();
    expect(await screen.findByRole('textbox', { name: 'Agent 指令' })).toBeDisabled();
    expect(screen.getByRole('textbox', { name: 'Agent 指令' })).toHaveAttribute(
      'placeholder', '这条对话只能查看历史；请新建对话',
    );
  });

  it('renames a saved conversation without losing its transcript', async () => {
    const user = userEvent.setup();
    render(withProviders(<AgentPage />, '/agent/preview-agent-saved'));

    await screen.findByRole('heading', { level: 2, name: '检查工作区状态' });
    await user.click(screen.getByRole('button', { name: '重命名' }));
    const input = await screen.findByLabelText('对话标题');
    await user.clear(input);
    await user.type(input, '新的对话标题');
    await user.click(screen.getByRole('button', { name: '保存' }));

    expect(await screen.findByRole('heading', { level: 2, name: '新的对话标题' })).toBeInTheDocument();
    const transcript = screen.getByRole('region', { name: 'Agent 对话内容' });
    expect(within(transcript).getByText('当前有 1 个项目待审核，建议先处理审核批次。')).toBeInTheDocument();
  });

  it('shows a readable plain-text preview for Markdown session summaries', async () => {
    const source = createPreviewDataSource();
    source.listAgentSessions = async () => [{
      id: 'markdown-preview',
      title: 'Markdown 摘要',
      created: 1,
      updated: 2,
      status: 'idle',
      message_count: 2,
      context_available: true,
      preview: [
        '## 已发生的情况',
        '',
        '**补齐完成！**',
        '',
        '| job | 状态 | 结果 |',
        '| --- | :-: | ---: |',
        '| forge | 完成 | 18/18 |',
        '',
        '```bash',
        'npm test',
        '```',
        '',
        '查看[构建日志](https://example.com/build)和 `npm run build`。',
        '',
        '![状态图](https://example.com/status.png)',
      ].join('\n'),
    }];

    render(withProviders(<AgentPage />, '/agent', source));

    const item = await screen.findByRole('button', { name: /Markdown 摘要/ });
    const preview = item.querySelector('p');
    expect(preview).not.toBeNull();
    expect(preview).toHaveTextContent('已发生的情况');
    expect(preview).toHaveTextContent('补齐完成！');
    expect(preview).toHaveTextContent('job');
    expect(preview).toHaveTextContent('状态');
    expect(preview).toHaveTextContent('结果');
    expect(preview).toHaveTextContent('npm test');
    expect(preview).toHaveTextContent('构建日志');
    expect(preview).toHaveTextContent('npm run build');
    expect(preview).toHaveTextContent('状态图');
    expect(item.querySelector('img')).toBeNull();
    expect(preview).not.toHaveTextContent('##');
    expect(preview).not.toHaveTextContent('**');
    expect(preview).not.toHaveTextContent('---');
    expect(preview).not.toHaveTextContent('```');
    expect(preview).not.toHaveTextContent('https://example.com');
  });

  it('groups runs of commands while leaving a single command inline', () => {
    const messages: AgentMessage[] = [
      { id: 'u1', role: 'user', text: 'run', ts: 1 },
      { id: 'c1', role: 'command', item_id: 'c1', command: 'pwd', status: 'completed', exit_code: 0, ts: 2 },
      { id: 'c2', role: 'command', item_id: 'c2', command: 'ls', status: 'completed', exit_code: 0, ts: 3 },
      { id: 'a1', role: 'assistant', text: 'done', ts: 4 },
      { id: 'c3', role: 'command', item_id: 'c3', command: 'df -h', status: 'completed', exit_code: 0, ts: 5 },
    ];
    const items = groupAgentTranscript(messages);
    expect(items.map((item) => item.kind)).toEqual(['message', 'commands', 'message', 'message']);
    const grouped = items[1];
    expect(grouped.kind).toBe('commands');
    if (grouped.kind === 'commands') {
      expect(grouped.messages.map((message) => message.command)).toEqual(['pwd', 'ls']);
    }
  });

  it('marks the first activity after each user message for an avatar', () => {
    const messages: AgentMessage[] = [
      { id: 'u1', role: 'user', text: 'one', ts: 1 },
      { id: 'th1', role: 'thinking', text: 'plan', status: 'completed', ts: 2 },
      { id: 'a1', role: 'assistant', text: 'first', ts: 3 },
      { id: 't1', role: 'tool', item_id: 't1', server: 'latent-forge', tool: 'x', arguments: {}, status: 'completed', ts: 4 },
      { id: 'a2', role: 'assistant', text: 'second', ts: 5 },
      { id: 'u2', role: 'user', text: 'two', ts: 6 },
      { id: 'a3', role: 'assistant', text: 'third', ts: 7 },
    ];
    expect([...firstActivityKeys(groupAgentTranscript(messages))]).toEqual(['th1', 'a3']);
  });
});
