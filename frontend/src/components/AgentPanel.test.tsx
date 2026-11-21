import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AgentPanel } from './AgentPanel';
import { DataSourceProvider } from '../app/DataSourceContext';
import { PreviewProvider } from '../app/PreviewContext';
import { createPreviewDataSource } from '../preview/previewSource';
import { useAgentStore } from '../store/agent';

describe('AgentPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    useAgentStore.setState({ open: true, historyOpen: false });
  });

  it('runs a tool-backed conversation in the preview source', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
    render(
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

    await user.click(await screen.findByRole('button', { name: '检查这个项目下一步该做什么' }));
    expect(await screen.findByText('ldp_list_datasets')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: '工作区检查' })).toBeInTheDocument();
    }, { timeout: 3_000 });
    const items = screen.getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('待审核');
    expect(items[0]).toHaveTextContent('1 个项目');
    expect(screen.getByText('caption').tagName).toBe('CODE');
  });
});
