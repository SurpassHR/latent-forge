import { beforeEach, describe, expect, it } from 'vitest';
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
  return render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <StudioProvider labels={appLabels}>
          <AgentRuntimePanel />
        </StudioProvider>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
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
});
