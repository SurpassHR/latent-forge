import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { CropPage } from './CropPage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import { useStudioStore } from '../../store/studio';

afterEach(() => {
  vi.restoreAllMocks();
});

async function renderCropPage() {
  const source = createPreviewDataSource();
  const base = await source.getCropStatus('miku_stage_02');
  vi.spyOn(source, 'getCropStatus').mockResolvedValue({
    ...base,
    total: 2,
    cropped: 0,
    skipped: 0,
    upscale_needed: 0,
    items: [
      { ...base.items[0], file: 'wide.jpg', source_size: [2000, 1000], width: 2000, height: 1000 },
      { ...base.items[1], file: 'tall.jpg', source_size: [1200, 1500], width: 1200, height: 1500 },
    ],
  });
  useStudioStore.setState({ cropAspect: 'auto' });
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={['/project/miku_stage_02/crop']}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/project/:name/crop" element={<CropPage />} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
  return source;
}

describe('CropPage automatic crop aspect', () => {
  it('auto-matches each source, supports fixed/free choices, and stages crops until save', async () => {
    const user = userEvent.setup();
    const source = await renderCropPage();
    const saveSpy = vi.spyOn(source, 'cropUpscaledItem');

    const select = await screen.findByLabelText('裁剪比例');
    expect(select).toHaveValue('auto');
    expect(screen.getByRole('option', { name: '2:1 宽幅' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '1:2 竖幅' })).toBeInTheDocument();
    expect(screen.getByText('自动 · 2:1')).toBeInTheDocument();
    expect(screen.getByText('最接近：2:1 · 宽幅')).toBeInTheDocument();
    expect(screen.getAllByText('2000 × 1000').length).toBeGreaterThanOrEqual(2);

    await user.selectOptions(select, '1:2');
    expect(select).toHaveValue('1:2');
    expect(screen.getAllByText('500 × 1000').length).toBeGreaterThanOrEqual(2);
    await user.selectOptions(select, 'auto');
    expect(screen.getByText('自动 · 2:1')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '下一张' }));
    expect(await screen.findByText('自动 · 4:5')).toBeInTheDocument();
    expect(select).toHaveValue('auto');
    expect(screen.getAllByText('1200 × 1500').length).toBeGreaterThanOrEqual(2);
    expect(saveSpy).not.toHaveBeenCalled();

    await user.selectOptions(select, '3:4');
    expect(select).toHaveValue('3:4');
    expect(screen.queryByText(/^自动 · /)).not.toBeInTheDocument();
    expect(screen.getAllByText('1125 × 1500').length).toBeGreaterThanOrEqual(2);

    const refit = screen.getByRole('button', { name: '重新适配' });
    expect(refit).toBeEnabled();
    await user.click(refit);

    await user.selectOptions(select, 'free');
    expect(select).toHaveValue('free');
    expect(refit).toBeDisabled();
    expect(screen.getAllByText('1200 × 1500').length).toBeGreaterThanOrEqual(2);

    await user.selectOptions(select, 'auto');
    expect(screen.getByText('自动 · 4:5')).toBeInTheDocument();
    expect(refit).toBeEnabled();
    expect(saveSpy).not.toHaveBeenCalled();
  });
});
