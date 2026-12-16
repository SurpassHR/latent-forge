import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { I2iCaptionPanel } from './I2iCaptionPanel';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import type { DatasetDetail, I2iInstructionReport, I2iState } from '../../api/types';

const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard);
  else delete (navigator as unknown as { clipboard?: unknown }).clipboard;
});

class FakeClipboardItem {
  readonly types: string[];
  constructor(readonly data: Record<string, Blob>) {
    this.types = Object.keys(data);
  }
}

const i2i: I2iState = {
  type: 'i2i',
  trigger: 'pair',
  edit_instruction: '',
  caption_mode: 'instruction',
  instruction_mode: true,
  finalized: true,
  sides: {
    start: { total: 2, available: [], paired: 2, finalized: 2, captioned: 2 },
    end: { total: 2, available: [], paired: 2, finalized: 2, captioned: 2 },
  },
  pairs: [
    {
      id: '0001', start: 'start_a.png', end: 'end_a.png',
      start_width: 800, start_height: 1000, end_width: 800, end_height: 1000,
      start_caption: 'anime start caption', end_caption: 'photo end caption',
      start_captioned: true, end_captioned: true,
    },
    {
      id: '0002', start: 'start_b.png', end: 'end_b.png',
      start_width: 800, start_height: 1000, end_width: 800, end_height: 1000,
      start_instruction: 'Remove the mosaic and restore the detail.',
      end_instruction: 'Remove the mosaic and restore the detail.',
      instruction: 'Remove the mosaic and restore the detail.',
      start_captioned: true, end_captioned: true,
    },
  ],
};

const dataset: DatasetDetail = {
  name: 'i2i_demo',
  type: 'i2i',
  built: false,
  has_raw: true,
  trigger: 'pair',
  caption_mode: 'instruction',
  items: [],
  i2i,
};

const unfinalizedDataset: DatasetDetail = {
  ...dataset,
  i2i: {
    ...i2i,
    finalized: false,
    sides: {
      start: { ...i2i.sides.start, finalized: 0 },
      end: { ...i2i.sides.end, finalized: 0 },
    },
  },
};

function installThumbUrls(source: ReturnType<typeof createPreviewDataSource>) {
  source.thumbUrl = (url: string, _version?: number | string, width = 360) => {
    if (!url.startsWith('/data/')) return url;
    const params = new URLSearchParams({
      path: url.slice('/data/'.length),
      w: String(width),
    });
    return `/api/thumb?${params.toString()}`;
  };
}

function renderPanel(
  configure?: (source: ReturnType<typeof createPreviewDataSource>) => void,
  panelDataset: DatasetDetail = dataset,
) {
  const source = createPreviewDataSource();
  source.getDataset = async (name) => (name === panelDataset.name ? panelDataset : Promise.reject(new Error('missing')));
  configure?.(source);
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={['/project/i2i_demo/caption']}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/project/:name/caption" element={<I2iCaptionPanel name={panelDataset.name} dataset={panelDataset} />} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('I2iCaptionPanel image list', () => {
  it('loads unfinalized pair images from the inbox and links to the pairing stage', async () => {
    renderPanel(installThumbUrls, unfinalizedDataset);

    expect(await screen.findByText('anime start caption')).toBeInTheDocument();
    expect(screen.getByText(/当前预览来自 _i2i\/inbox/)).toBeInTheDocument();
    expect(screen.getByText(/完成配对后才能保存手动打标 \/ 开始打标/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /去配对页完成配对/ })).toHaveAttribute('href', '/project/i2i_demo/pairs');
    for (const button of screen.getAllByRole('button', { name: '预览指令' })) {
      expect(button).toBeDisabled();
    }

    const expected = [
      ['0001', 'start', 'start_a.png'],
      ['0001', 'end', 'end_a.png'],
      ['0002', 'start', 'start_b.png'],
      ['0002', 'end', 'end_b.png'],
    ] as const;
    for (const [pairId, side, file] of expected) {
      const image = screen.getByRole('img', { name: `${pairId} ${side} ${file}` });
      const fullUrl = `/data/raw/i2i_demo/_i2i/inbox/${side}/${file}`;
      const thumb = new URL(image.getAttribute('src') || '', 'http://localhost');
      expect(thumb.pathname).toBe('/api/thumb');
      expect(thumb.searchParams.get('path')).toBe(`raw/i2i_demo/_i2i/inbox/${side}/${file}`);
      expect(thumb.searchParams.get('w')).toBe('420');
      expect(image).toHaveAttribute('data-copy-src', fullUrl);
      expect(image.closest('a')).toBeNull();
    }
  });

  it('keeps finalized pair images on the raw start/end paths', async () => {
    renderPanel(installThumbUrls);

    expect(await screen.findByText('anime start caption')).toBeInTheDocument();
    expect(screen.queryByText(/当前预览来自 _i2i\/inbox/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /去配对页完成配对/ })).not.toBeInTheDocument();

    const expected = [
      ['0001', 'start', 'start_a.png'],
      ['0001', 'end', 'end_a.png'],
      ['0002', 'start', 'start_b.png'],
      ['0002', 'end', 'end_b.png'],
    ] as const;
    for (const [pairId, side, file] of expected) {
      const image = screen.getByRole('img', { name: `${pairId} ${side} ${file}` });
      const fullUrl = `/data/raw/i2i_demo/${side}/${file}`;
      const thumb = new URL(image.getAttribute('src') || '', 'http://localhost');
      expect(thumb.pathname).toBe('/api/thumb');
      expect(thumb.searchParams.get('path')).toBe(`raw/i2i_demo/${side}/${file}`);
      expect(thumb.searchParams.get('w')).toBe('420');
      expect(image).toHaveAttribute('data-copy-src', fullUrl);
      expect(image.closest('a')).toBeNull();
    }
  });

  it('shows a readable fallback instead of a broken image when loading fails', async () => {
    renderPanel(installThumbUrls, unfinalizedDataset);
    await screen.findByText('anime start caption');

    fireEvent.error(screen.getByRole('img', { name: '0001 start start_a.png' }));

    expect(await screen.findByText('图片文件未找到，请完成配对或检查文件')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: '0001 start start_a.png' })).not.toBeInTheDocument();
  });

  it('shows both image sides and their captions or instructions', async () => {
    renderPanel();

    expect(await screen.findByText('anime start caption')).toBeInTheDocument();
    expect(screen.getByText('photo end caption')).toBeInTheDocument();
    expect(screen.getAllByAltText(/start_a\.png|end_a\.png/)).toHaveLength(2);
    expect(screen.getAllByAltText(/start_a\.png|end_a\.png/)[0].closest('a')).toBeNull();
    expect(screen.getAllByText('Remove the mosaic and restore the detail.').length).toBeGreaterThan(0);
  });

  it('filters to instruction pairs', async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText('anime start caption');

    await user.selectOptions(screen.getByLabelText('筛选 i2i 图像'), 'instruction');

    await waitFor(() => {
      expect(screen.queryByText('anime start caption')).not.toBeInTheDocument();
      expect(screen.getAllByText('Remove the mosaic and restore the detail.').length).toBeGreaterThan(0);
    });
  });

  it('shows rejected instruction reasons instead of the old value', async () => {
    const user = userEvent.setup();
    const report: I2iInstructionReport = {
      ok: true,
      mode: 'instruction',
      dry_run: false,
      analyzed: 0,
      total_pairs: 2,
      would_write: 1,
      written: 1,
      skipped: 0,
      skipped_total: 1,
      skipped_pairs: [{ pair: '0001', file: 'end_a.png', reason: 'exceeds max_words (3)' }],
      skipped_degenerate: [],
      skipped_existing: [],
      pairs: [
        {
          pair: '0001', start: 'start_a.png', end: 'end_a.png', censoring_type: 'unknown',
          status: 'rejected', instruction: '',
          requested_instruction: 'Remove the censorship and restore the hidden detail.',
          effective_instruction: 'Remove the old censorship.',
          template: 'explicit', skip_reason: 'exceeds max_words (3)',
          reason: 'exceeds max_words (3)', rejection_reason: 'exceeds max_words (3)',
          written: false, would_write: false,
        },
        {
          pair: '0002', start: 'start_b.png', end: 'end_b.png', censoring_type: 'unknown',
          status: 'written', instruction: 'Remove the mosaic and restore the detail.',
          requested_instruction: 'Remove the mosaic and restore the detail.',
          effective_instruction: 'Remove the mosaic and restore the detail.',
          template: 'explicit', skip_reason: '', reason: '', rejection_reason: '',
          written: true, would_write: true,
        },
      ],
      errors: [],
      violations: [{ pair: '0001', file: 'end_a.png', reason: 'exceeds max_words (3)' }],
      long_pairs: [],
      exclude_suggested: [],
      template_usage: { explicit: 2 },
      template_warnings: [],
      rollback_file: '',
    };
    renderPanel((source) => {
      source.startI2iCaption = async () => report;
    });
    await screen.findByText('anime start caption');

    await user.click(screen.getAllByRole('button', { name: '预览指令' })[0]);

    expect(await screen.findByText('rejected')).toBeInTheDocument();
    expect(screen.getAllByText(/exceeds max_words \(3\)/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/请求：Remove the censorship/).length).toBeGreaterThan(0);
  });

  it('right-click copies the full original pair image rather than the 420px preview', async () => {
    const user = userEvent.setup();
    const write = vi.fn(async (_items: unknown[]) => undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write } });
    vi.stubGlobal('ClipboardItem', FakeClipboardItem);
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => new Blob(['png'], { type: 'image/png' }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    renderPanel();
    await screen.findByText('anime start caption');
    const image = screen.getByRole('img', { name: '0001 start start_a.png' });

    fireEvent.contextMenu(image);
    await user.click(screen.getByRole('menuitem', { name: '复制图片' }));

    await waitFor(() => expect(write).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith('/data/raw/i2i_demo/start/start_a.png', { credentials: 'same-origin' });
    const item = write.mock.calls[0][0][0] as unknown as FakeClipboardItem;
    expect(item.data['image/png'].type).toBe('image/png');
  });

  it('selects a pair and saves manual captions from the sidebar', async () => {
    const user = userEvent.setup();
    const calls: Array<{
      name: string;
      pairId: string;
      input: { start_caption?: string; end_caption?: string; instruction?: string };
    }> = [];
    renderPanel((source) => {
      source.updateI2iPairCaption = async (name, pairId, input) => {
        calls.push({ name, pairId, input });
        return {
          ...dataset,
          i2i: {
            ...i2i,
            pairs: i2i.pairs.map((pair) => (pair.id === pairId ? {
              ...pair,
              start_caption: input.start_caption ?? pair.start_caption,
              end_caption: input.end_caption ?? pair.end_caption,
              instruction: input.instruction ?? pair.instruction,
              start_instruction: input.instruction ?? pair.start_instruction,
              end_instruction: input.instruction ?? pair.end_instruction,
              start_captioned: true,
              end_captioned: true,
            } : pair)),
          },
        };
      };
    });
    await screen.findByText('anime start caption');

    await user.click(screen.getByAltText('0001 start start_a.png'));
    const start = await screen.findByLabelText('START caption');
    await user.clear(start);
    await user.type(start, 'edited start');
    const end = screen.getByLabelText('END caption');
    await user.clear(end);
    await user.type(end, 'edited end');
    const instruction = screen.getByLabelText('编辑指令（两侧 .txt）');
    await user.clear(instruction);
    await user.type(instruction, 'Remove mosaic.');
    await user.click(screen.getByRole('button', { name: '保存这对' }));

    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toMatchObject({
      name: 'i2i_demo',
      pairId: '0001',
      input: {
        start_caption: 'edited start',
        end_caption: 'edited end',
        instruction: 'Remove mosaic.',
      },
    });
    expect(await screen.findByText('已保存')).toBeInTheDocument();

    await user.click(screen.getByText('I2I · CAPTION'));
    await waitFor(() => {
      expect(screen.queryByLabelText('START caption')).not.toBeInTheDocument();
    });
  });
});
