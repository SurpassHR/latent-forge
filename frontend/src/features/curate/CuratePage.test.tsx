import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { CuratePage } from './CuratePage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';

function renderCurate() {
  const source = createPreviewDataSource();
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={['/project/miku_stage_02/curate']}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/project/:name/curate" element={<CuratePage />} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
  return source;
}

describe('CuratePage duplicate', () => {
  it('copies a contact-sheet image into the current review session', async () => {
    const user = userEvent.setup();
    renderCurate();

    const buttons = await screen.findAllByRole('button', { name: 'Duplicate' }, { timeout: 5_000 });
    await user.click(buttons[0]);

    expect(await screen.findByText(/已复制 preview_001\.jpg → 0000\.jpg/)).toBeInTheDocument();
    expect(screen.getByText('0000.jpg')).toBeInTheDocument();
  });

  it('supports the D shortcut and keeps the duplicate active', async () => {
    const user = userEvent.setup();
    renderCurate();

    await screen.findAllByRole('button', { name: 'Duplicate' }, { timeout: 5_000 });
    await user.keyboard('d');

    expect(await screen.findByText(/已复制 preview_001\.jpg → 0000\.jpg/)).toBeInTheDocument();
    expect(screen.getByText('当前 1 / 13')).toBeInTheDocument();
  });

  it('does not reuse a rejected numbered name in preview mode', async () => {
    const source = createPreviewDataSource();
    const first = await source.duplicateReviewItem('preview-review', 'preview_001.jpg');
    expect(first.item.file).toBe('0000.jpg');
    await source.rejectFiles('preview-review', ['0000.jpg']);

    const second = await source.duplicateReviewItem('preview-review', 'preview_002.jpg');

    expect(second.item.file).toBe('0001.jpg');
  });
});
