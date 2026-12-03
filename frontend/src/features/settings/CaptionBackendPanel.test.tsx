import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { CaptionBackendPanel } from './CaptionBackendPanel';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';

function renderPanel() {
  const source = createPreviewDataSource();
  return render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter>
          <StudioProvider labels={appLabels}>
            <CaptionBackendPanel />
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('CaptionBackendPanel', () => {
  beforeEach(() => localStorage.clear());

  it('loads the model list from the selected provider instead of requiring manual input', async () => {
    const user = userEvent.setup();
    renderPanel();

    await screen.findByRole('heading', { name: '打标后端实例' });
    await user.selectOptions(await screen.findByLabelText('打标方式'), 'openai');
    await user.selectOptions(await screen.findByLabelText('Provider'), 'studio_local');

    await waitFor(() => {
      const model = screen.getByLabelText('模型');
      expect(model.tagName).toBe('SELECT');
    });
    const model = screen.getByLabelText('模型');
    expect(model).toHaveValue('');
    expect(screen.queryByRole('option', { name: /Text Only/ })).not.toBeInTheDocument();
    await user.selectOptions(model, 'local/vision-agent');
    expect(model).toHaveValue('local/vision-agent');
  });

  it('discovers models after a Base URL is entered', async () => {
    const user = userEvent.setup();
    renderPanel();

    await screen.findByRole('heading', { name: '打标后端实例' });
    await user.selectOptions(await screen.findByLabelText('打标方式'), 'openai');
    const baseUrl = await screen.findByLabelText('Base URL');
    await user.type(baseUrl, 'https://api.example/v1');

    await waitFor(() => {
      const model = screen.getByLabelText('模型');
      expect(model.tagName).toBe('SELECT');
    }, { timeout: 3_000 });
    expect(await screen.findByRole('option', { name: /gpt-4o-mini/ })).toBeInTheDocument();
  });
});
