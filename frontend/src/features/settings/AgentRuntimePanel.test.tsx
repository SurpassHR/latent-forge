import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StudioProvider } from '@xmsthc/studio-ui';
import { AgentRuntimePanel } from './AgentRuntimePanel';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';

function renderPanel() {
  const source = createPreviewDataSource();
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <StudioProvider labels={appLabels}>
          <AgentRuntimePanel />
        </StudioProvider>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
  return source;
}

describe('AgentRuntimePanel', () => {
  beforeEach(() => localStorage.clear());

  it('saves a Studio Agent model and can return to the Pi default', async () => {
    const user = userEvent.setup();
    renderPanel();

    expect(await screen.findByRole('heading', { name: 'Pi Agent 运行时' })).toBeInTheDocument();
    const select = await screen.findByLabelText('Studio Agent 模型');
    await user.selectOptions(select, 'deepseek|deepseek-flash');
    await user.click(screen.getByRole('button', { name: '保存模型' }));

    await waitFor(() => expect(screen.getByText('Studio 覆盖')).toBeInTheDocument());
    expect(select).toHaveValue('deepseek|deepseek-flash');
    expect(screen.getAllByText('deepseek/deepseek-flash').length).toBeGreaterThan(0);

    await user.selectOptions(select, '');
    await user.click(screen.getByRole('button', { name: '保存模型' }));

    await waitFor(() => expect(screen.getByText('Pi 默认')).toBeInTheDocument());
    expect(select).toHaveValue('');
  });

  it('saves an API key into the Studio-owned Pi runtime config', async () => {
    const user = userEvent.setup();
    const source = renderPanel();
    const save = vi.spyOn(source, 'saveAgentAuth');

    await screen.findByRole('heading', { name: 'Pi Agent 运行时' });
    await waitFor(() => expect(screen.getByLabelText('Pi Agent Provider')).toBeInTheDocument());
    await user.selectOptions(screen.getByLabelText('Pi Agent Provider'), 'opencode-go');
    await user.type(screen.getByLabelText('Pi Agent API Key'), 'runtime-secret');
    await user.click(screen.getByRole('button', { name: '保存 API Key' }));

    expect(save).toHaveBeenCalledWith({
      provider_id: 'opencode-go', method: 'api_key', api_key: 'runtime-secret',
    });
    expect(await screen.findByText(/API Key 已写入 Studio 独立配置/)).toBeInTheDocument();
    expect(screen.getByText('api_key')).toBeInTheDocument();
  });
});
