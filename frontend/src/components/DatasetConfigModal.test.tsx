import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StudioProvider } from '@xmsthc/studio-ui';
import { DataSourceProvider } from '../app/DataSourceContext';
import { appLabels } from '../app/uiLabels';
import type { StudioDataSource } from '../api/source';
import type { DatasetSummary, SchemeResponse } from '../api/types';
import { DatasetConfigModal } from './DatasetConfigModal';

const SCHEMES = {
  default: 'anime_character',
  schemes: [{
    id: 'anime_character',
    label: 'Anime Character',
    english_label: 'Anime Character',
    description: 'Character captions',
    trigger_policy: 'optional',
    trigger_hint: '例如 miku',
    uses_trigger: true,
    images: { min: 1, target: 10, max: 100 },
    steps: { mode: 'linear', per_image: 1, min: 1, max: 10, checkpoint_every: 1 },
    training: { rank: 16, alpha: 16, hint: 'LoRA' },
  }],
} as SchemeResponse;

function makeSource() {
  const updateDatasetConfig = vi.fn(async (name: string, input: Record<string, unknown>) => ({
    ok: true,
    old_name: name,
    name: String(input.name || name),
    trigger: String(input.trigger || ''),
    scheme: String(input.scheme || ''),
    series: String(input.series || ''),
    series_changed: true,
    renamed: false,
    trigger_changed: false,
    captions_updated: 0,
  }));
  const source = {
    mode: 'api' as const,
    listDatasets: vi.fn(async () => [
      { name: 'demo', series: 'Miku' },
      { name: 'other', series: 'Alpha' },
    ] as unknown as DatasetSummary[]),
    getSchemes: vi.fn(async () => SCHEMES),
    updateDatasetConfig,
    thumbUrl: (url: string) => url,
  };
  return {
    source: source as unknown as StudioDataSource,
    updateDatasetConfig,
  };
}

function renderModal(
  source: StudioDataSource,
  dataset: { name: string; trigger?: string; scheme?: string; series?: string; type?: 't2i' | 'i2i' },
  onSaved = vi.fn(),
  onClose = vi.fn(),
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={client}>
        <StudioProvider labels={appLabels}>
          <DatasetConfigModal dataset={dataset} open onClose={onClose} onSaved={onSaved} />
        </StudioProvider>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('DatasetConfigModal series field', () => {
  it('offers existing series, saves a new series and invalidates queries', async () => {
    const user = userEvent.setup();
    const { source, updateDatasetConfig } = makeSource();
    const onSaved = vi.fn();
    const onClose = vi.fn();
    renderModal(source, {
      name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'Miku', type: 't2i',
    }, onSaved, onClose);

    const seriesInput = await screen.findByRole('combobox', { name: '系列' });
    expect(seriesInput).toHaveValue('Miku');
    expect(seriesInput).toHaveAttribute('aria-expanded', 'false');
    await user.click(seriesInput);
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    await waitFor(() => {
      expect(within(listbox).getAllByRole('option').map((option) => option.textContent))
        .toEqual(expect.arrayContaining(['Alpha', 'Miku']));
    });
    expect(seriesInput).toHaveAttribute('aria-expanded', 'true');
    expect(within(listbox).getByRole('option', { name: 'Miku' })).toHaveAttribute('aria-selected', 'true');
    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: '保存配置' })).toBeDisabled();

    await user.clear(seriesInput);
    await user.type(seriesInput, '  New Series  ');
    expect(screen.getByRole('button', { name: '保存配置' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: '保存配置' }));

    await waitFor(() => expect(updateDatasetConfig).toHaveBeenCalledWith(
      'demo',
      expect.objectContaining({
        name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'New Series',
      }),
    ));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(onClose).toHaveBeenCalled();
  });

  it('clears the series by saving a blank value', async () => {
    const user = userEvent.setup();
    const { source, updateDatasetConfig } = makeSource();
    renderModal(source, {
      name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'Miku', type: 't2i',
    });

    const seriesInput = await screen.findByRole('combobox', { name: '系列' });
    await user.clear(seriesInput);
    expect(screen.getByRole('button', { name: '保存配置' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: '保存配置' }));
    await waitFor(() => expect(updateDatasetConfig).toHaveBeenCalledWith(
      'demo', expect.objectContaining({ series: '' }),
    ));
  });

  it('blocks path-like series names and never submits them', async () => {
    const user = userEvent.setup();
    const { source, updateDatasetConfig } = makeSource();
    renderModal(source, { name: 'demo', trigger: 'miku', scheme: 'anime_character', series: '', type: 't2i' });

    const seriesInput = await screen.findByRole('combobox', { name: '系列' });
    await user.type(seriesInput, 'bad/../name');
    expect(await screen.findByText('系列名称不能包含 /、\\ 或 ..')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '保存配置' })).toBeDisabled();
    expect(updateDatasetConfig).not.toHaveBeenCalled();
  });
});
