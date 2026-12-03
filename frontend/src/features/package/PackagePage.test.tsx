import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { PackagePage } from './PackagePage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import type { StudioDataSource } from '../../api/source';

function renderPackage(source: StudioDataSource) {
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={['/project/moonlit_anime/package']}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/project/:name/package" element={<PackagePage />} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('PackagePage pending sync', () => {
  it('warns about unsynced raw images and can merge them incrementally', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const originalGet = source.getDataset.bind(source);
    let pending = 2;
    source.getDataset = async (name) => ({
      ...(await originalGet(name)),
      built: true,
      last_sync: '2026-12-03T10:00:00+00:00',
      pending_sync: {
        count: pending,
        files: Array.from({ length: pending }, (_, index) => `raw_new_${index}.png`),
      },
    });
    source.syncPending = vi.fn(async (name) => {
      const appendedCount = pending;
      pending = 0;
      const detail = await originalGet(name);
      const captioned = detail.items.filter((item) => item.captioned).length;
      const counts = {
        images: detail.items.length,
        captioned,
        uncaptioned: detail.items.length - captioned,
      };
      return {
        ok: true,
        appended: [],
        appended_count: appendedCount,
        counts,
        ...counts,
        pending_sync: { count: 0, files: [] },
        last_sync: '2026-12-03T10:01:00+00:00',
      };
    });

    renderPackage(source);
    expect(await screen.findByText('2 张原图未同步')).toBeInTheDocument();
    expect(screen.getByText('最近同步')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '增量并入' }));

    expect(await screen.findByText(/已增量并入 2 张，现有 \d+ 个条目/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText('2 张原图未同步')).not.toBeInTheDocument();
    });
    expect(source.syncPending).toHaveBeenCalledWith('moonlit_anime');
  });

  it('warns inside the export dialog without blocking the download', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    source.getDataset = async (name) => ({
      ...(await createPreviewDataSource().getDataset(name)),
      built: true,
      pending_sync: { count: 1, files: ['raw_new.png'] },
    });

    renderPackage(source);
    await user.click(await screen.findByRole('button', { name: '导出 .zip' }));

    expect(await screen.findByText('1 张原图尚未同步')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '仍然下载 .zip' })).toBeEnabled();
    expect(screen.getByRole('button', { name: '先增量并入' })).toBeInTheDocument();
  });
});
