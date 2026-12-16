import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { queryKeys } from '../../app/query';
import { appLabels } from '../../app/uiLabels';
import type { StudioDataSource } from '../../api/source';
import type { BulkDeleteDatasetsResult, DatasetDetail, DatasetSummary, JobSummary, SchemeResponse } from '../../api/types';
import { LibraryPage } from './LibraryPage';

vi.mock('../../components/AppShell', () => ({
  AppShell: ({ children, commandBar }: { children: ReactNode; commandBar?: ReactNode }) => (
    <div>
      <div data-testid="command-bar">{commandBar}</div>
      {children}
    </div>
  ),
}));

const SCHEMES: SchemeResponse = {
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
};

function makeDataset(overrides: Partial<DatasetSummary> & { name: string }): DatasetSummary {
  return {
    type: 't2i',
    scheme: 'anime_character',
    series: '',
    images: 4,
    captioned: 4,
    trigger: 'miku',
    cover: '',
    built: true,
    has_raw: false,
    mtime: 1700000000,
    ...overrides,
  };
}

function makeJob(overrides: Partial<JobSummary> & { name: string }): JobSummary {
  return {
    id: `job_${overrides.name}`,
    status: 'review',
    stage: 'fetch',
    progress: 0.3,
    kind: 'pipeline',
    ...overrides,
  };
}

function makeSource(initial: DatasetSummary[], initialJobs: JobSummary[] = []) {
  let datasets = [...initial];
  let jobs = [...initialJobs];
  const source = {
    mode: 'api' as const,
    listDatasets: vi.fn(async () => [...datasets]),
    listJobs: vi.fn(async () => [...jobs]),
    getSchemes: vi.fn(async () => SCHEMES),
    getServerStatus: vi.fn(async () => ({ running: true })),
    createT2iDataset: vi.fn(async () => ({} as DatasetDetail)),
    createI2iDataset: vi.fn(async () => ({} as DatasetDetail)),
    importDataset: vi.fn(async (_files: File[], name: string) => ({
      name, imported: 2, captioned: 2,
    })),
    updateDatasetConfig: vi.fn(async (name: string, input: Record<string, unknown>) => ({
      ok: true, old_name: name, name: String(input.name || name),
      trigger: String(input.trigger || ''), scheme: String(input.scheme || ''),
      series: String(input.series || ''), series_changed: true,
      renamed: false, trigger_changed: false, captions_updated: 0,
    })),
    deleteDataset: vi.fn(async (name: string) => {
      datasets = datasets.filter((dataset) => dataset.name !== name);
    }),
    bulkDeleteDatasets: vi.fn(async (
      names: string[], _raw: boolean, cancelReview = false,
    ): Promise<BulkDeleteDatasetsResult> => {
      if (cancelReview) {
        jobs = jobs.filter((job) => !(names.includes(job.name) && job.status === 'review'));
      }
      datasets = datasets.filter((dataset) => !names.includes(dataset.name));
      return { ok: true, deleted: names, failed: [] };
    }),
    discardRaw: vi.fn(async (name: string, cancelReview = false) => {
      if (cancelReview) {
        jobs = jobs.filter((job) => !(job.name === name && job.status === 'review'));
      }
      datasets = datasets.filter((dataset) => dataset.name !== name);
    }),
    mergeDatasets: vi.fn(async (input: { names: string[]; name: string }) => ({
      ok: true, name: input.name, images: 4, captioned: 4, sources: input.names,
    })),
    thumbUrl: (url: string) => url,
  };
  return { source: source as unknown as StudioDataSource, calls: source };
}

function renderLibrary(source: StudioDataSource) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return {
    ...render(
      <DataSourceProvider source={source}>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/library']}>
            <StudioProvider labels={appLabels}>
              <Routes>
                <Route path="/library" element={<LibraryPage />} />
                <Route path="/project/:name/:stage" element={<div>project-route</div>} />
                <Route path="/collect" element={<div>collect-route</div>} />
              </Routes>
            </StudioProvider>
          </MemoryRouter>
        </QueryClientProvider>
      </DataSourceProvider>,
    ),
    client,
  };
}

describe('LibraryPage series directories', () => {
  it('groups same-series datasets into one collapsible directory and keeps ungrouped cards', async () => {
    const user = userEvent.setup();
    const { source } = makeSource([
      makeDataset({ name: 'miku_a', series: 'Miku', images: 4, captioned: 4 }),
      makeDataset({ name: 'miku_b', series: 'Miku', images: 4, captioned: 1 }),
      makeDataset({ name: 'loose', series: '', images: 2, captioned: 2 }),
    ]);
    renderLibrary(source);

    expect(await screen.findByText('miku_a')).toBeInTheDocument();
    const header = screen.getByRole('button', { name: /Miku/ });
    expect(header).toHaveAttribute('aria-expanded', 'true');
    expect(header).toHaveTextContent('2 个数据集');
    expect(header).toHaveTextContent('1 可训练');
    const panel = document.getElementById(header.getAttribute('aria-controls') || '');
    expect(panel).not.toBeNull();
    expect(within(panel!).getByText('miku_a')).toBeInTheDocument();
    expect(within(panel!).getByText('miku_b')).toBeInTheDocument();
    expect(screen.getAllByText('miku_a')).toHaveLength(1);

    expect(screen.getByRole('region', { name: '未分组数据集' })).toBeInTheDocument();
    expect(screen.getByText('loose')).toBeInTheDocument();

    await user.click(header);
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(panel).toHaveAttribute('hidden');
    expect(panel).not.toBeVisible();

    header.focus();
    await user.keyboard('{Enter}');
    expect(header).toHaveAttribute('aria-expanded', 'true');
    expect(panel).toBeVisible();
    await user.keyboard(' ');
    expect(header).toHaveAttribute('aria-expanded', 'false');
  });

  it('searches series names and dataset names, hides empty filtered directories, and keeps selection counts', async () => {
    const user = userEvent.setup();
    const { source } = makeSource([
      makeDataset({ name: 'miku_a', series: 'Miku', images: 4, captioned: 4, built: true }),
      makeDataset({ name: 'miku_b', series: 'Miku', images: 4, captioned: 1, built: true }),
      makeDataset({ name: 'kirby_a', series: 'Kirby', type: 't2i', built: false, live: false, orphan: true, note: '已放弃', images: 2, captioned: 0 }),
      makeDataset({ name: 'loose', series: '', built: false, images: 1, captioned: 0 }),
    ]);
    renderLibrary(source);
    await screen.findByText('miku_a');

    const search = screen.getByPlaceholderText('搜索项目名或系列名');
    await user.type(search, 'Miku');
    expect(screen.getByText('miku_a')).toBeInTheDocument();
    expect(screen.getByText('miku_b')).toBeInTheDocument();
    expect(screen.queryByText('kirby_a')).not.toBeInTheDocument();
    expect(screen.queryByText('loose')).not.toBeInTheDocument();
    expect(screen.getByTestId('command-bar')).toHaveTextContent('2 / 4 个项目');

    await user.click(screen.getByRole('button', { name: '全选' }));
    expect(screen.getByTestId('command-bar')).toHaveTextContent('已选 2 / 4');
    expect(screen.getByRole('button', { name: '取消选择 miku_a' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '合并所选' })).toBeEnabled();

    const header = screen.getByRole('button', { name: /Miku/ });
    await user.click(header);
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByTestId('command-bar')).toHaveTextContent('已选 2 / 4');
    await user.click(header);
    expect(header).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: '取消选择 miku_a' })).toHaveAttribute('aria-pressed', 'true');

    await user.clear(search);
    await user.type(search, 'loose');
    expect(screen.queryByRole('button', { name: /Miku/ })).not.toBeInTheDocument();
    expect(screen.getByText('loose')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '取消选择' }));

    await user.clear(search);
    await user.click(screen.getByRole('button', { name: '待恢复 1' }));
    expect(await screen.findByText('kirby_a')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Miku/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Kirby/ })).toBeInTheDocument();
    expect(screen.queryByText('loose')).not.toBeInTheDocument();
    expect(screen.getByTestId('command-bar')).toHaveTextContent('1 / 4 个项目');

    await user.click(screen.getByRole('button', { name: '可训练 1' }));
    expect(await screen.findByText('miku_a')).toBeInTheDocument();
    expect(screen.queryByText('miku_b')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Miku/ })).toHaveTextContent('1 个数据集');
    expect(screen.queryByRole('button', { name: /Kirby/ })).not.toBeInTheDocument();
  });

  it('keeps merge and bulk delete wired to selections from different series groups', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({ name: 'alpha_one', series: 'Alpha' }),
      makeDataset({ name: 'beta_one', series: 'Beta' }),
    ]);
    renderLibrary(source);
    await screen.findByText('alpha_one');

    await user.click(screen.getByRole('button', { name: '选择 alpha_one' }));
    await user.click(screen.getByRole('button', { name: '选择 beta_one' }));
    expect(screen.getByTestId('command-bar')).toHaveTextContent('已选 2 / 2');
    expect(screen.getByRole('button', { name: '合并所选' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: '合并所选' }));
    const mergeDialog = await screen.findByRole('dialog', { name: '合并数据集' });
    expect(within(mergeDialog).getByText('alpha_one')).toBeInTheDocument();
    expect(within(mergeDialog).getByText('beta_one')).toBeInTheDocument();
    await user.click(within(mergeDialog).getByRole('button', { name: '取消' }));

    await user.click(screen.getByRole('button', { name: '删除所选' }));
    const deleteDialog = await screen.findByRole('dialog', { name: /删除 2 个数据集/ });
    await user.click(within(deleteDialog).getByRole('button', { name: '批量删除' }));
    await waitFor(() => expect(calls.bulkDeleteDatasets).toHaveBeenCalledWith(
      ['alpha_one', 'beta_one'], false,
    ));
    expect(await screen.findByText('还没有数据集')).toBeInTheDocument();
  });

  it('removes the directory when its last dataset is deleted', async () => {
    const user = userEvent.setup();
    const { source } = makeSource([
      makeDataset({ name: 'miku_a', series: 'Miku' }),
      makeDataset({ name: 'miku_b', series: 'Miku' }),
      makeDataset({ name: 'solo', series: 'Solo' }),
    ]);
    renderLibrary(source);
    await screen.findByText('miku_a');
    expect(screen.getByRole('button', { name: /Solo/ })).toBeInTheDocument();

    const card = screen.getByRole('article', { name: '数据集 solo' });
    await user.click(within(card).getByRole('button', { name: '删除数据集' }));
    const dialog = await screen.findByRole('dialog', { name: /删除.*solo/ });
    await user.click(within(dialog).getByRole('button', { name: '删除数据集' }));

    await waitFor(() => expect(screen.queryByRole('button', { name: /Solo/ })).not.toBeInTheDocument());
    expect(screen.queryByText('solo')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Miku/ })).toHaveTextContent('2 个数据集');
  });

  it('offers existing series or a new name when creating a T2I dataset', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([makeDataset({ name: 'existing', series: 'Miku' })]);
    renderLibrary(source);
    await screen.findByText('existing');

    await user.click(screen.getAllByRole('button', { name: '新建' })[0]);
    const dialog = await screen.findByRole('dialog', { name: '新建数据集' });
    await user.type(within(dialog).getByLabelText('数据集名'), 'new_t2i');
    const seriesInput = within(dialog).getByRole('combobox', { name: '系列' });
    expect(seriesInput).toHaveAttribute('aria-expanded', 'false');
    await user.click(seriesInput);
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    expect(within(listbox).getByRole('option', { name: 'Miku' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.type(seriesInput, '  New Series  ');
    await user.click(within(dialog).getByRole('button', { name: '创建并开始' }));
    await waitFor(() => expect(calls.createT2iDataset).toHaveBeenCalledWith({
      name: 'new_t2i', trigger: '', scheme: 'anime_character', series: 'New Series',
    }));
  });

  it('uses a selected existing series when creating an I2I dataset', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([makeDataset({ name: 'existing', series: 'Miku' })]);
    renderLibrary(source);
    await screen.findByText('existing');

    await user.click(screen.getAllByRole('button', { name: '新建' })[0]);
    const dialog = await screen.findByRole('dialog', { name: '新建数据集' });
    await user.click(within(dialog).getByRole('button', { name: /I2I/ }));
    await user.type(within(dialog).getByLabelText('数据集名'), 'new_i2i');
    const seriesInput = within(dialog).getByRole('combobox', { name: '系列' });
    await user.click(seriesInput);
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    await user.click(within(listbox).getByRole('option', { name: 'Miku' }));
    expect(seriesInput).toHaveValue('Miku');
    expect(seriesInput).toHaveAttribute('aria-expanded', 'false');
    await user.click(within(dialog).getByRole('button', { name: '创建并去配对' }));
    await waitFor(() => expect(calls.createI2iDataset).toHaveBeenCalledWith(expect.objectContaining({
      name: 'new_i2i', trigger: '', scheme: 'anime_character', series: 'Miku',
    })));
  });

  it('lets the kohya import dialog choose an existing series or enter a new one', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([makeDataset({ name: 'existing', series: 'Miku' })]);
    renderLibrary(source);
    await screen.findByText('existing');

    await user.click(screen.getByRole('button', { name: '导入 kohya' }));
    const dialog = await screen.findByRole('dialog', { name: '导入 kohya 数据集' });
    const [folderInput] = Array.from(dialog.querySelectorAll<HTMLInputElement>('input[type="file"]'));
    const file = new File(['pixels'], '01.jpg', { type: 'image/jpeg' });
    await user.upload(folderInput, file);
    await user.type(within(dialog).getByLabelText('数据集名'), ' imported_series ');
    await user.type(within(dialog).getByLabelText('触发词'), ' trig ');
    const seriesInput = within(dialog).getByRole('combobox', { name: '系列' });
    await user.click(seriesInput);
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    expect(within(listbox).getByRole('option', { name: 'Miku' })).toBeInTheDocument();
    await user.click(within(listbox).getByRole('option', { name: 'Miku' }));
    expect(seriesInput).toHaveValue('Miku');
    await user.clear(seriesInput);
    await user.type(seriesInput, 'Imported Series');
    await user.click(within(dialog).getByRole('button', { name: '导入' }));
    await waitFor(() => expect(calls.importDataset).toHaveBeenCalledWith(
      [file], 'imported_series', 'trig', 'Imported Series',
    ));
  });

  it('deletes a raw-only dataset through discardRaw after dangerous confirmation', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({
        name: 'raw_only', built: false, has_raw: true, empty: false,
        orphan: true, note: '未登记', images: 2, captioned: 0, reviewed: false,
      }),
    ]);
    renderLibrary(source);
    await screen.findByText('raw_only');

    await user.click(screen.getByRole('button', { name: '选择 raw_only' }));
    expect(screen.getByTestId('command-bar')).toHaveTextContent('已选 1 / 1');
    const card = screen.getByRole('article', { name: '数据集 raw_only' });
    await user.click(within(card).getByRole('button', { name: '删除数据集' }));

    const dialog = await screen.findByRole('dialog', { name: /删除「raw_only」的原始采集/ });
    expect(within(dialog).getByText('会删除原始采集目录和记录，不可恢复。')).toBeInTheDocument();
    expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: '删除原始采集' }));

    await waitFor(() => expect(calls.discardRaw).toHaveBeenCalledWith('raw_only'));
    expect(calls.deleteDataset).not.toHaveBeenCalled();
    expect(await screen.findByText('还没有数据集')).toBeInTheDocument();
  });

  it('abandons a review-stage raw-only job before discarding it', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({
        name: 'review_a', built: false, has_raw: true, empty: false,
        live: true, stage_status: 'review', dormant: true, images: 2, captioned: 0,
      }),
    ], [makeJob({ name: 'review_a', status: 'review', dormant: true })]);
    renderLibrary(source);
    await screen.findByText('review_a');

    const card = screen.getByRole('article', { name: '数据集 review_a' });
    await user.click(within(card).getByRole('button', { name: '删除数据集' }));
    const dialog = await screen.findByRole('dialog', { name: /放弃审核并删除「review_a」/ });
    expect(within(dialog).getByText(/会先放弃本轮审核任务，再丢弃原始采集目录和记录，不可恢复/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: '放弃审核并删除' }));

    await waitFor(() => expect(calls.discardRaw).toHaveBeenCalledWith('review_a', true));
    expect(await screen.findByText('还没有数据集')).toBeInTheDocument();
  });

  it('shows a readable protection reason when a raw-only task is still running', async () => {
    const user = userEvent.setup();
    const message = '该采集有进行中的任务（状态 running，阶段 fetch），请等待完成或先停止任务后再删除';
    const { source, calls } = makeSource([
      makeDataset({
        name: 'raw_running', built: false, has_raw: true, empty: false,
        live: true, stage_status: 'running', images: 2, captioned: 0,
      }),
    ], [makeJob({ name: 'raw_running', status: 'running', stage: 'fetch' })]);
    calls.discardRaw.mockRejectedValueOnce(new Error(message));
    renderLibrary(source);
    await screen.findByText('raw_running');

    const card = screen.getByRole('article', { name: '数据集 raw_running' });
    await user.click(within(card).getByRole('button', { name: '删除数据集' }));
    const dialog = await screen.findByRole('dialog', { name: /删除「raw_running」的原始采集/ });
    await user.click(within(dialog).getByRole('button', { name: '删除原始采集' }));

    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('等待完成或先停止任务');
    expect(dialog).toBeInTheDocument();
    expect(screen.getByRole('article', { name: '数据集 raw_running' })).toBeInTheDocument();
    expect((await screen.findAllByText(message)).length).toBeGreaterThanOrEqual(1);
  });

  it('bulk-deletes mixed dataset types with the review-cancel flag', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({ name: 'built_a', built: true, has_raw: true }),
      makeDataset({
        name: 'raw_b', built: false, has_raw: true, empty: false,
        orphan: true, images: 2, captioned: 0,
      }),
      makeDataset({ name: 'empty_t2i', built: false, has_raw: true, empty: true, images: 0, captioned: 0 }),
      makeDataset({ name: 'i2i_c', type: 'i2i', built: false, has_raw: true, images: 0, captioned: 0 }),
      makeDataset({
        name: 'review_d', built: false, has_raw: true, empty: false,
        live: true, stage_status: 'review', dormant: true, images: 2, captioned: 0,
      }),
    ], [makeJob({ name: 'review_d', status: 'review', dormant: true })]);
    renderLibrary(source);
    await screen.findByText('built_a');

    await user.click(screen.getByRole('button', { name: '全选' }));
    expect(screen.getByTestId('command-bar')).toHaveTextContent('已选 5 / 5');
    await user.click(screen.getByRole('button', { name: '删除所选' }));

    const dialog = await screen.findByRole('dialog', { name: '删除 5 个数据集？' });
    expect(within(dialog).getByText(/其中 2 个未组装采集会直接删除原始采集目录和记录，不可恢复/)).toBeInTheDocument();
    expect(within(dialog).getByText(/其中 1 个待审核任务会先放弃本轮审核，再丢弃原始采集目录和记录/)).toBeInTheDocument();
    expect(within(dialog).getByRole('checkbox', { name: /同时删除这些数据集的原始采集目录/ })).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: '批量删除' }));

    await waitFor(() => expect(calls.bulkDeleteDatasets).toHaveBeenCalledWith(
      ['built_a', 'raw_b', 'empty_t2i', 'i2i_c', 'review_d'], false, true,
    ));
    expect(await screen.findByText('还没有数据集')).toBeInTheDocument();
  });

  it('reports per-item bulk failures and keeps only failed names selected', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({ name: 'built_a', built: true }),
      makeDataset({ name: 'raw_b', built: false, has_raw: true, empty: false, orphan: true, images: 2, captioned: 0 }),
    ]);
    calls.bulkDeleteDatasets.mockImplementationOnce(async () => ({
      ok: false,
      deleted: ['built_a'],
      failed: [{
        name: 'raw_b',
        error: '该采集有进行中的任务（状态 running，阶段 fetch），请等待完成或先停止任务后再删除',
      }],
    }));
    renderLibrary(source);
    await screen.findByText('built_a');

    await user.click(screen.getByRole('button', { name: '全选' }));
    await user.click(screen.getByRole('button', { name: '删除所选' }));
    const dialog = await screen.findByRole('dialog', { name: '删除 2 个数据集？' });
    await user.click(within(dialog).getByRole('button', { name: '批量删除' }));

    await waitFor(() => expect(calls.bulkDeleteDatasets).toHaveBeenCalledWith(['built_a', 'raw_b'], false));
    expect(screen.getByTestId('command-bar')).toHaveTextContent('已选 1 / 2');
    expect(screen.getByRole('button', { name: '取消选择 raw_b' })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByText(/已删除 1 个，失败 1 个：raw_b：.*等待完成或先停止任务/)).toBeInTheDocument();
  });

  it('keeps a series directory until its last member is deleted', async () => {
    const user = userEvent.setup();
    const { source } = makeSource([
      makeDataset({ name: 'miku_a', series: 'Miku' }),
      makeDataset({ name: 'miku_b', series: 'Miku' }),
      makeDataset({ name: 'other', series: 'Other' }),
    ]);
    renderLibrary(source);
    await screen.findByText('miku_a');

    await user.click(screen.getByRole('button', { name: '选择 miku_a' }));
    await user.click(screen.getByRole('button', { name: '删除所选' }));
    let dialog = await screen.findByRole('dialog', { name: '删除 1 个数据集？' });
    await user.click(within(dialog).getByRole('button', { name: '批量删除' }));
    await waitFor(() => expect(screen.queryByText('miku_a')).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Miku/ })).toHaveTextContent('1 个数据集');
    expect(screen.getByRole('button', { name: /Other/ })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '选择 miku_b' }));
    await user.click(screen.getByRole('button', { name: '删除所选' }));
    dialog = await screen.findByRole('dialog', { name: '删除 1 个数据集？' });
    await user.click(within(dialog).getByRole('button', { name: '批量删除' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: /Miku/ })).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Other/ })).toBeInTheDocument();
  });

  it('preserves the assembled dataset confirmation and delete-raw checkbox', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({ name: 'assembled', built: true, has_raw: true }),
    ]);
    renderLibrary(source);
    await screen.findByText('assembled');

    const card = screen.getByRole('article', { name: '数据集 assembled' });
    await user.click(within(card).getByRole('button', { name: '删除数据集' }));
    const dialog = await screen.findByRole('dialog', { name: /删除「assembled」/ });
    expect(within(dialog).getByText('数据集目录会被删除，此操作不可恢复。')).toBeInTheDocument();
    const checkbox = within(dialog).getByRole('checkbox', { name: '同时删除原始采集目录（已抓取图片，不可恢复）' });
    await user.click(checkbox);
    await user.click(within(dialog).getByRole('button', { name: '删除数据集' }));

    await waitFor(() => expect(calls.deleteDataset).toHaveBeenCalledWith('assembled', true));
    expect(calls.discardRaw).not.toHaveBeenCalled();
    expect(await screen.findByText('还没有数据集')).toBeInTheDocument();
  });

  it('keeps dataset config edits and an open series menu through a datasets refetch', async () => {
    const user = userEvent.setup();
    const { source, calls } = makeSource([
      makeDataset({ name: 'demo', trigger: 'miku', scheme: 'anime_character', series: 'Miku' }),
    ]);
    const { client } = renderLibrary(source);
    await screen.findByText('demo');

    const card = screen.getByRole('article', { name: '数据集 demo' });
    await user.click(within(card).getByRole('button', { name: '数据集配置' }));
    const dialog = await screen.findByRole('dialog', { name: '数据集配置' });
    const nameInput = within(dialog).getByRole('textbox', { name: '数据集名称' });
    const triggerInput = within(dialog).getByRole('textbox', { name: '触发词' });
    const seriesInput = within(dialog).getByRole('combobox', { name: '系列' });
    await waitFor(() => expect(seriesInput).toHaveValue('Miku'));

    await user.clear(nameInput);
    await user.type(nameInput, 'renamed_demo');
    await user.clear(triggerInput);
    await user.type(triggerInput, 'new_trigger');
    await user.click(seriesInput);
    const listbox = await screen.findByRole('listbox', { name: '系列选项' });
    await within(listbox).findByRole('option', { name: 'Miku' });
    await user.clear(seriesInput);
    await user.type(seriesInput, 'Draft Series');
    expect(seriesInput).toHaveAttribute('aria-expanded', 'true');

    calls.listDatasets.mockImplementation(async () => [
      makeDataset({
        name: 'demo', trigger: 'server_trigger', scheme: 'realistic_photo', series: 'Server Series',
      }),
      makeDataset({ name: 'extra', trigger: 'extra_trigger', series: 'New Server Series' }),
    ]);
    await act(async () => {
      await client.refetchQueries({ queryKey: queryKeys.datasets });
    });

    await waitFor(() => expect(
      within(screen.getByRole('listbox', { name: '系列选项' })).getByRole('option', { name: 'Server Series' }),
    ).toBeInTheDocument());
    expect(nameInput).toHaveValue('renamed_demo');
    expect(triggerInput).toHaveValue('new_trigger');
    expect(seriesInput).toHaveValue('Draft Series');
    expect(seriesInput).toHaveAttribute('aria-expanded', 'true');

    await user.keyboard('{Escape}');
    const saveButton = within(dialog).getByRole('button', { name: '保存配置' });
    expect(saveButton).toBeEnabled();
    await user.click(saveButton);
    await waitFor(() => expect(calls.updateDatasetConfig).toHaveBeenCalledWith(
      'demo',
      expect.objectContaining({
        name: 'renamed_demo', trigger: 'new_trigger', series: 'Draft Series',
      }),
    ));
  });
});
