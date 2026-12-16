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

function makeScheme(id: string, label: string): SchemeResponse['schemes'][number] {
  return {
    id,
    label,
    english_label: label,
    description: `${label} captions`,
    trigger_policy: 'optional',
    trigger_hint: '例如 miku',
    uses_trigger: true,
    images: { min: 1, target: 10, max: 100 },
    steps: { mode: 'linear', per_image: 1, min: 1, max: 10, checkpoint_every: 1 },
    training: { rank: 16, alpha: 16, hint: 'LoRA' },
  };
}

const SCHEMES: SchemeResponse = {
  default: 'anime_character',
  schemes: [
    makeScheme('anime_character', 'Anime Character'),
    makeScheme('realistic_photo', 'Realistic Photo'),
    makeScheme('illustration_clean', 'Illustration Clean'),
  ],
};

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

type DatasetInput = {
  name: string;
  trigger?: string;
  scheme?: string;
  series?: string;
  type?: 't2i' | 'i2i';
  edit_instruction?: string;
  caption_mode?: string;
};

function renderModal(
  source: StudioDataSource,
  dataset: DatasetInput,
  onSaved = vi.fn(),
  onClose = vi.fn(),
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  const renderTree = (nextDataset: DatasetInput | null, open = true) => (
    <DataSourceProvider source={source}>
      <QueryClientProvider client={client}>
        <StudioProvider labels={appLabels}>
          <DatasetConfigModal dataset={nextDataset} open={open} onClose={onClose} onSaved={onSaved} />
        </StudioProvider>
      </QueryClientProvider>
    </DataSourceProvider>
  );
  const result = render(renderTree(dataset));
  return {
    ...result,
    client,
    rerenderModal: (nextDataset: DatasetInput | null, open = true) => {
      result.rerender(renderTree(nextDataset, open));
    },
  };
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

  it('keeps edits, validation errors, focus and an open series menu across same-name refreshes', async () => {
    const user = userEvent.setup();
    const { source, updateDatasetConfig } = makeSource();
    const { rerenderModal } = renderModal(source, {
      name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'Miku',
      type: 'i2i', edit_instruction: 'old instruction', caption_mode: 'long',
    });
    const saveButton = screen.getByRole('button', { name: '保存配置' });
    expect(saveButton).toBeDisabled();

    // A background refresh with changed server values and a new object still
    // represents the same target, so untouched fields stay disabled.
    rerenderModal({
      name: 'demo', trigger: 'server trigger', scheme: 'illustration_clean', series: 'Server Series',
      type: 'i2i', edit_instruction: 'server instruction', caption_mode: 'sd',
    });
    await screen.findByRole('option', { name: 'Anime Character' });
    expect(screen.getByRole('textbox', { name: '数据集名称' })).toHaveValue('demo');
    expect(screen.getByRole('textbox', { name: '触发词' })).toHaveValue('miku');
    expect(screen.getByRole('combobox', { name: '训练 scheme' })).toHaveValue('anime_character');
    expect(screen.getByRole('combobox', { name: '系列' })).toHaveValue('Miku');
    expect(screen.getByRole('textbox', { name: 'Edit 指令' })).toHaveValue('old instruction');
    expect(screen.getByRole('combobox', { name: 'Caption 模式' })).toHaveValue('long');
    expect(saveButton).toBeDisabled();

    const nameInput = screen.getByRole('textbox', { name: '数据集名称' }) as HTMLInputElement;
    const triggerInput = screen.getByRole('textbox', { name: '触发词' });
    const schemeSelect = screen.getByRole('combobox', { name: '训练 scheme' });
    const seriesInput = screen.getByRole('combobox', { name: '系列' });
    const editInput = screen.getByRole('textbox', { name: 'Edit 指令' });
    const captionSelect = screen.getByRole('combobox', { name: 'Caption 模式' });

    await screen.findByRole('option', { name: 'Realistic Photo' });
    await user.clear(nameInput);
    await user.type(nameInput, 'renamed_demo');
    await user.clear(triggerInput);
    await user.type(triggerInput, 'new_trigger');
    await user.selectOptions(schemeSelect, 'realistic_photo');
    await user.clear(editInput);
    await user.type(editInput, 'new instruction');
    await user.selectOptions(captionSelect, 'booru');

    await user.click(seriesInput);
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    await within(listbox).findByRole('option', { name: 'Miku' });
    await user.clear(seriesInput);
    await user.type(seriesInput, 'bad/name');
    const validationMessage = await screen.findByText('系列名称不能包含 /、\\ 或 ..');

    rerenderModal({
      name: 'demo', trigger: 'server trigger 2', scheme: 'illustration_clean', series: 'Server Series',
      type: 'i2i', edit_instruction: 'server instruction 2', caption_mode: 'sd',
    });
    expect(seriesInput).toHaveValue('bad/name');
    expect(seriesInput).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('listbox', { name: '系列选项' })).toBeInTheDocument();
    expect(validationMessage).toBeInTheDocument();

    await user.click(nameInput);
    nameInput.setSelectionRange(nameInput.value.length, nameInput.value.length);
    rerenderModal({
      name: 'demo', trigger: 'server trigger 3', scheme: 'illustration_clean', series: 'Server Series 2',
      type: 'i2i', edit_instruction: 'server instruction 3', caption_mode: 'sd',
    });
    expect(nameInput).toHaveValue('renamed_demo');
    expect(triggerInput).toHaveValue('new_trigger');
    expect(schemeSelect).toHaveValue('realistic_photo');
    expect(seriesInput).toHaveValue('bad/name');
    expect(editInput).toHaveValue('new instruction');
    expect(captionSelect).toHaveValue('booru');
    expect(screen.getByText('系列名称不能包含 /、\\ 或 ..')).toBeInTheDocument();
    expect(nameInput).toHaveFocus();
    expect(nameInput.selectionStart).toBe('renamed_demo'.length);
    await user.keyboard('_v2');
    expect(nameInput).toHaveValue('renamed_demo_v2');

    await user.clear(seriesInput);
    await user.type(seriesInput, 'New Series');
    expect(screen.queryByText('系列名称不能包含 /、\\ 或 ..')).not.toBeInTheDocument();
    expect(saveButton).toBeEnabled();
    await user.click(saveButton);

    await waitFor(() => expect(updateDatasetConfig).toHaveBeenCalledWith(
      'demo',
      expect.objectContaining({
        name: 'renamed_demo_v2',
        trigger: 'new_trigger',
        scheme: 'realistic_photo',
        series: 'New Series',
        edit_instruction: 'new instruction',
        caption_mode: 'booru',
      }),
    ));
  });

  it('reinitializes when the target dataset name changes while open', async () => {
    const user = userEvent.setup();
    const { source } = makeSource();
    const { rerenderModal } = renderModal(source, {
      name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'Miku', type: 't2i',
    });
    const nameInput = screen.getByRole('textbox', { name: '数据集名称' });
    await user.clear(nameInput);
    await user.type(nameInput, 'draft_name');

    rerenderModal({
      name: 'other', trigger: 'alpha-trigger', scheme: 'realistic_photo', series: 'Alpha', type: 't2i',
    });

    await waitFor(() => expect(screen.getByRole('textbox', { name: '数据集名称' })).toHaveValue('other'));
    expect(screen.getByRole('textbox', { name: '触发词' })).toHaveValue('alpha-trigger');
    expect(screen.getByRole('combobox', { name: '训练 scheme' })).toHaveValue('realistic_photo');
    expect(screen.getByRole('combobox', { name: '系列' })).toHaveValue('Alpha');
    expect(screen.getByRole('button', { name: '保存配置' })).toBeDisabled();
  });

  it('reinitializes from the latest props after closing and reopening the same dataset', async () => {
    const user = userEvent.setup();
    const { source } = makeSource();
    const { rerenderModal } = renderModal(source, {
      name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'Miku', type: 'i2i',
      edit_instruction: 'old instruction', caption_mode: 'long',
    });
    const nameInput = screen.getByRole('textbox', { name: '数据集名称' });
    const seriesInput = screen.getByRole('combobox', { name: '系列' });
    await user.clear(nameInput);
    await user.type(nameInput, 'unsaved_name');
    await user.clear(seriesInput);
    await user.type(seriesInput, 'bad/name');
    expect(await screen.findByText('系列名称不能包含 /、\\ 或 ..')).toBeInTheDocument();

    rerenderModal({
      name: 'demo', trigger: 'server trigger', scheme: 'realistic_photo', series: 'Server Series', type: 'i2i',
      edit_instruction: 'server instruction', caption_mode: 'casual',
    }, false);
    expect(screen.queryByRole('dialog', { name: '数据集配置' })).not.toBeInTheDocument();
    rerenderModal({
      name: 'demo', trigger: 'latest-trigger', scheme: 'realistic_photo', series: 'Latest Series', type: 'i2i',
      edit_instruction: 'latest instruction', caption_mode: 'casual',
    }, true);

    await waitFor(() => expect(screen.getByRole('textbox', { name: '数据集名称' })).toHaveValue('demo'));
    expect(screen.getByRole('textbox', { name: '触发词' })).toHaveValue('latest-trigger');
    expect(screen.getByRole('combobox', { name: '训练 scheme' })).toHaveValue('realistic_photo');
    expect(screen.getByRole('combobox', { name: '系列' })).toHaveValue('Latest Series');
    expect(screen.getByRole('textbox', { name: 'Edit 指令' })).toHaveValue('latest instruction');
    expect(screen.getByRole('combobox', { name: 'Caption 模式' })).toHaveValue('casual');
    expect(screen.queryByText('系列名称不能包含 /、\\ 或 ..')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '保存配置' })).toBeDisabled();
  });
});
