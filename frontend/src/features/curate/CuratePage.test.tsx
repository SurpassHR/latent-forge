import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { CuratePage } from './CuratePage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import { useStudioStore } from '../../store/studio';

const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

afterEach(() => {
  vi.restoreAllMocks();
  if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard);
  else delete (navigator as unknown as { clipboard?: unknown }).clipboard;
});

function stubClipboardRead(blobs: Blob[]) {
  const read = vi.fn(async () => (
    blobs.length
      ? [{
        types: blobs.map((blob) => blob.type),
        getType: async (type: string) => blobs.find((blob) => blob.type === type) as Blob,
      }]
      : []
  ));
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { read } });
  return read;
}

function pasteEvent(target: EventTarget, files: File[]) {
  const event = new Event('paste', { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'clipboardData', {
    value: { files, items: files.map((file) => ({ kind: 'file', getAsFile: () => file })) },
  });
  target.dispatchEvent(event);
  return event;
}

function renderCurate(source = createPreviewDataSource(), name = 'miku_stage_02') {
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={[`/project/${name}/curate`]}>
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

function rawPreviewSource() {
  const source = createPreviewDataSource();
  vi.spyOn(source, 'listJobs').mockResolvedValue([]);
  return source;
}

describe('CuratePage raw mode image CRUD', () => {
  it('rejects selected images through the raw API and restores them from undo', async () => {
    const user = userEvent.setup();
    const source = rawPreviewSource();
    const rejectRaw = vi.spyOn(source, 'rejectRawFiles');
    const restoreRaw = vi.spyOn(source, 'restoreRawFiles');
    renderCurate(source, 'ayaka_portrait');

    await screen.findByTestId('review-tile-0018.jpg');
    expect(screen.getByText('数据集原图 · 12 张')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '选择 0018.jpg' }));
    await user.click(screen.getByRole('button', { name: '选择 0019.jpg' }));
    await user.click(screen.getByRole('button', { name: '排除 2' }));

    expect(rejectRaw).toHaveBeenCalledWith('ayaka_portrait', ['0018.jpg', '0019.jpg']);
    expect(await screen.findByText(/数据集原图 · 10 张/)).toBeInTheDocument();
    expect(screen.getAllByText(/已排除 2 张/).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('review-tile-0018.jpg')).not.toBeInTheDocument();
    expect(await screen.findByText(/已排除 2 张/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '撤销' }));
    await waitFor(() => expect(restoreRaw).toHaveBeenCalledWith('ayaka_portrait', ['0018.jpg', '0019.jpg']));
    expect(await screen.findByTestId('review-tile-0018.jpg')).toBeInTheDocument();
  });

  it('shows tile and inspector reject actions and supports the X shortcut', async () => {
    const user = userEvent.setup();
    const source = rawPreviewSource();
    const rejectRaw = vi.spyOn(source, 'rejectRawFiles');
    renderCurate(source, 'ayaka_portrait');

    const tile = await screen.findByTestId('review-tile-0018.jpg');
    await user.click(within(tile).getByRole('button', { name: '排除' }));
    expect(rejectRaw).toHaveBeenCalledWith('ayaka_portrait', ['0018.jpg']);
    expect(await screen.findByText(/数据集原图 · 11 张/)).toBeInTheDocument();

    await screen.findByTestId('review-tile-0019.jpg');
    await user.keyboard('x');
    await waitFor(() => expect(rejectRaw).toHaveBeenLastCalledWith('ayaka_portrait', ['0019.jpg']));
    expect(await screen.findByText(/数据集原图 · 10 张/)).toBeInTheDocument();

    const inspectorButtons = screen.getAllByRole('button', { name: '排除' });
    expect(inspectorButtons.length).toBeGreaterThan(1);
  });

  it('restores all rejected raw images from the inspector', async () => {
    const user = userEvent.setup();
    const source = rawPreviewSource();
    const restoreRaw = vi.spyOn(source, 'restoreRawFiles');
    renderCurate(source, 'ayaka_portrait');

    const tile = await screen.findByTestId('review-tile-0018.jpg');
    await user.click(within(tile).getByRole('button', { name: '排除' }));
    await screen.findByText(/数据集原图 · 11 张/);
    await user.click(await screen.findByRole('button', { name: '恢复全部已排除 (1)' }));

    expect(restoreRaw).toHaveBeenCalledWith('ayaka_portrait', ['0018.jpg']);
    expect(await screen.findByTestId('review-tile-0018.jpg')).toBeInTheDocument();
  });

  it('rolls back the optimistic raw rejection when the API rejects it', async () => {
    const user = userEvent.setup();
    const source = rawPreviewSource();
    vi.spyOn(source, 'rejectRawFiles').mockRejectedValue(new Error('服务器拒绝排除'));
    renderCurate(source, 'ayaka_portrait');

    const tile = await screen.findByTestId('review-tile-0018.jpg');
    await user.click(within(tile).getByRole('button', { name: '排除' }));

    expect(await screen.findByText('服务器拒绝排除')).toBeInTheDocument();
    expect(await screen.findByTestId('review-tile-0018.jpg')).toBeInTheDocument();
    expect(screen.getByText('数据集原图 · 12 张')).toBeInTheDocument();
  });

  it('keeps job review exclusion on the job API and does not expose Duplicate in raw mode', async () => {
    const user = userEvent.setup();
    const source = rawPreviewSource();
    const rejectRaw = vi.spyOn(source, 'rejectRawFiles');
    renderCurate(source, 'ayaka_portrait');
    await screen.findByTestId('review-tile-0018.jpg');
    expect(screen.queryByRole('button', { name: 'Duplicate' })).not.toBeInTheDocument();
    expect(rejectRaw).not.toHaveBeenCalled();

    const reviewSource = createPreviewDataSource();
    const rejectJob = vi.spyOn(reviewSource, 'rejectFiles');
    renderCurate(reviewSource);
    const tile = await screen.findByTestId('review-tile-preview_001.jpg');
    await user.click(within(tile).getByRole('button', { name: '排除' }));
    await waitFor(() => expect(rejectJob).toHaveBeenCalledWith('preview-review', ['preview_001.jpg']));
  });
});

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

describe('CuratePage selection', () => {
  it('selects an image on click instead of opening the preview', async () => {
    const user = userEvent.setup();
    renderCurate();

    const tile = await screen.findByTestId('review-tile-preview_001.jpg');
    await user.click(within(tile).getByRole('button', { name: '选中 preview_001.jpg' }));

    expect(within(tile).getByRole('button', { name: '取消选中 preview_001.jpg' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('CuratePage export', () => {
  it('selects all images and exports them to a chosen directory', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const exportDirectory = vi.spyOn(source, 'exportReviewDirectory');
    renderCurate(source);

    await screen.findByTestId('review-tile-preview_001.jpg');
    await user.click(screen.getByRole('button', { name: '全选' }));
    expect(screen.getAllByText('已选 12 张')).toHaveLength(2);
    expect(screen.getByRole('button', { name: '取消全选' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '导出所选 (12)' }));
    const input = screen.getByLabelText('导出目录');
    await user.clear(input);
    await user.type(input, '/tmp/review-output');
    await user.click(screen.getByRole('button', { name: '导出到目录' }));

    expect(exportDirectory).toHaveBeenCalledWith(
      'miku_stage_02',
      expect.arrayContaining(['preview_001.jpg', 'preview_012.jpg']),
      '/tmp/review-output',
      'preview-review',
    );
    expect(exportDirectory.mock.calls[0][1]).toHaveLength(12);
    expect(await screen.findByText(/已导出 12 张图片到/)).toBeInTheDocument();
  });

  it('downloads selected images as a zip', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const exportZip = vi.spyOn(source, 'exportReviewZip');
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true, value: vi.fn(() => 'blob:review-export'),
    });
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true, value: vi.fn(),
    });
    renderCurate(source);

    await screen.findByTestId('review-tile-preview_001.jpg');
    await user.click(screen.getByRole('button', { name: '全选' }));
    await user.click(screen.getByRole('button', { name: '导出所选 (12)' }));
    await user.click(screen.getByRole('button', { name: '导出压缩包' }));

    expect(exportZip).toHaveBeenCalledWith(
      'miku_stage_02',
      expect.arrayContaining(['preview_001.jpg', 'preview_012.jpg']),
      'preview-review',
    );
    expect(anchorClick).toHaveBeenCalled();
    expect(await screen.findByText('已开始下载 12 张图片的 zip')).toBeInTheDocument();
  });
});

describe('CuratePage virtual folders', () => {
  it('creates a folder, batch-moves selected items, and filters the review grid', async () => {
    const user = userEvent.setup();
    renderCurate();

    await user.click(await screen.findByRole('button', { name: '新建虚拟文件夹' }));
    await user.type(screen.getByLabelText('文件夹名称'), '角色近景');
    await user.click(screen.getByRole('button', { name: '创建' }));

    expect(await screen.findByRole('button', { name: '角色近景，0 张' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '选择 preview_001.jpg' }));
    await user.click(screen.getByRole('button', { name: '选择 preview_002.jpg' }));
    await user.selectOptions(
      screen.getByLabelText('批量移动到文件夹'),
      screen.getByRole('option', { name: '角色近景' }),
    );

    expect(await screen.findByRole('button', { name: '角色近景，2 张' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '角色近景，2 张' }));

    expect(screen.getByTestId('review-tile-preview_001.jpg')).toBeInTheDocument();
    expect(screen.getByTestId('review-tile-preview_002.jpg')).toBeInTheDocument();
    expect(screen.queryByTestId('review-tile-preview_003.jpg')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '未分组 (Unfiled)，10 张' })).toBeInTheDocument();
  });

  it('moves a dragged review item into a folder', async () => {
    const source = createPreviewDataSource();
    const state = await source.createReviewFolder('miku_stage_02', '拖拽目标');
    const folder = state.folders[0];
    renderCurate(source);

    const values = new Map<string, string>();
    const types: string[] = [];
    const dataTransfer = {
      types,
      effectAllowed: 'none',
      dropEffect: 'none',
      setData(type: string, value: string) {
        values.set(type, value);
        if (!types.includes(type)) types.push(type);
      },
      getData(type: string) { return values.get(type) ?? ''; },
    } as unknown as DataTransfer;

    fireEvent.dragStart(await screen.findByTestId('review-tile-preview_001.jpg'), { dataTransfer });
    const target = screen.getByTestId(`review-folder-${folder.id}`);
    fireEvent.dragOver(target, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: '拖拽目标，1 张' })).toBeInTheDocument();
    });
    const refreshed = await source.getReviewFolders('miku_stage_02');
    expect(refreshed.assignments['preview_001.jpg']).toBe(folder.id);
  });

  it('renames and deletes a folder without removing review images', async () => {
    const user = userEvent.setup();
    renderCurate();

    await user.click(await screen.findByRole('button', { name: '新建虚拟文件夹' }));
    await user.type(screen.getByLabelText('文件夹名称'), '临时分组');
    await user.click(screen.getByRole('button', { name: '创建' }));
    await user.click(screen.getByRole('button', { name: '重命名文件夹 临时分组' }));
    const nameInput = screen.getByLabelText('文件夹名称');
    await user.clear(nameInput);
    await user.type(nameInput, '最终分组');
    await user.click(screen.getByRole('button', { name: '保存名称' }));

    await user.click(screen.getByRole('button', { name: '删除文件夹 最终分组' }));
    await user.click(screen.getByRole('button', { name: '删除文件夹' }));

    expect(await screen.findByText('还没有虚拟文件夹')).toBeInTheDocument();
    expect(screen.getByTestId('review-tile-preview_001.jpg')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '未分组 (Unfiled)，12 张' })).toBeInTheDocument();
  });

  it('keeps preview folder assignments when the review API is re-read', async () => {
    const source = createPreviewDataSource();
    const state = await source.createReviewFolder('miku_stage_02', '中文 文件夹');
    const folder = state.folders[0];
    await source.moveReviewItems('miku_stage_02', ['preview_001.jpg', 'preview_002.jpg'], folder.id);

    const roundTrip = await source.getReviewFolders('miku_stage_02');

    expect(roundTrip.folders).toEqual(state.folders);
    expect(roundTrip.assignments).toEqual({
      'preview_001.jpg': folder.id,
      'preview_002.jpg': folder.id,
    });
    const unfiled = await source.moveReviewItems('miku_stage_02', ['preview_001.jpg'], null);
    expect(unfiled.assignments).toEqual({ 'preview_002.jpg': folder.id });
  });
});

describe('CuratePage image paste', () => {
  it('shows the paste menu only on blank review space and imports a clipboard PNG through importRawImages', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const importSpy = vi.spyOn(source, 'importRawImages').mockResolvedValue({
      ok: true,
      name: 'miku_stage_02',
      imported: 1,
      files: ['clipboard.png'],
      skipped: {},
    });
    stubClipboardRead([new Blob(['png-bytes'], { type: 'image/png' })]);
    renderCurate(source);

    const tile = await screen.findByTestId('review-tile-preview_001.jpg');
    expect(fireEvent.contextMenu(tile)).toBe(true);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    const area = document.querySelector('[data-paste-area="curate"]') as HTMLElement;
    fireEvent.contextMenu(area, { clientX: 80, clientY: 120 });
    expect(await screen.findByRole('menuitem', { name: '粘贴图片' })).toBeInTheDocument();
    await user.click(screen.getByRole('menuitem', { name: '粘贴图片' }));

    await waitFor(() => expect(importSpy).toHaveBeenCalledTimes(1));
    expect(importSpy).toHaveBeenCalledWith('miku_stage_02', [expect.any(File)], 'paste');
    const pasted = importSpy.mock.calls[0][1][0];
    expect(pasted.name).toBe('clipboard.png');
    expect(pasted.type).toBe('image/png');
    expect(await screen.findByText(/已导入 1 张/)).toBeInTheDocument();

    const duplicateEvent = pasteEvent(window, importSpy.mock.calls[0][1]);
    expect(duplicateEvent.defaultPrevented).toBe(true);
    await Promise.resolve();
    expect(importSpy).toHaveBeenCalledTimes(1);
  });

  it('keeps the paste item disabled without clipboard access and reports an empty clipboard', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const importSpy = vi.spyOn(source, 'importRawImages');
    renderCurate(source);
    await screen.findByTestId('review-tile-preview_001.jpg');
    const area = document.querySelector('[data-paste-area="curate"]') as HTMLElement;

    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {} });
    fireEvent.contextMenu(area);
    expect(await screen.findByRole('menuitem', { name: '粘贴图片' })).toBeDisabled();
    fireEvent.keyDown(document, { key: 'Escape' });

    stubClipboardRead([]);
    fireEvent.contextMenu(area);
    const item = await screen.findByRole('menuitem', { name: '粘贴图片' });
    expect(item).toBeEnabled();
    await user.click(item);
    expect(await screen.findByText('剪贴板中没有图片')).toBeInTheDocument();
    expect(importSpy).not.toHaveBeenCalled();
  });

  it('imports on paste events, protects editable fields and open modals, and rejects GIFs before the API', async () => {
    const source = createPreviewDataSource();
    const importSpy = vi.spyOn(source, 'importRawImages').mockResolvedValue({
      ok: true,
      name: 'miku_stage_02',
      imported: 1,
      files: ['paste.png'],
      skipped: {},
    });
    renderCurate(source);
    await screen.findByTestId('review-tile-preview_001.jpg');

    const pasted = new File(['paste-png'], 'paste.png', { type: 'image/png' });
    const accepted = pasteEvent(window, [pasted]);
    expect(accepted.defaultPrevented).toBe(true);
    await waitFor(() => expect(importSpy).toHaveBeenCalledWith('miku_stage_02', [pasted], 'paste'));
    await waitFor(() => expect(screen.getByRole('button', { name: '导入图片' })).toBeEnabled());

    importSpy.mockClear();
    const input = document.createElement('input');
    document.body.appendChild(input);
    let inputEvent!: Event;
    act(() => {
      inputEvent = pasteEvent(input, [new File(['input-image'], 'input.png', { type: 'image/png' })]);
    });
    expect(inputEvent.defaultPrevented).toBe(false);
    await Promise.resolve();
    expect(importSpy).not.toHaveBeenCalled();
    input.remove();

    const gif = new File(['gif'], 'anim.gif', { type: 'image/gif' });
    act(() => {
      pasteEvent(window, [gif]);
    });
    expect(await screen.findByText(/没有找到可导入的图片/)).toBeInTheDocument();
    expect(importSpy).not.toHaveBeenCalled();

    const previewButton = screen.getAllByRole('button', { name: '预览' })
      .find((button) => button.textContent?.trim() === '预览') as HTMLElement;
    await userEvent.setup().click(previewButton);
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    let modalEvent!: Event;
    act(() => {
      modalEvent = pasteEvent(window, [new File(['modal-image'], 'modal.png', { type: 'image/png' })]);
    });
    expect(modalEvent.defaultPrevented).toBe(false);
    await Promise.resolve();
    expect(importSpy).not.toHaveBeenCalled();
  });
});

describe('CuratePage automatic crop aspect', () => {
  it('matches each image independently, supports manual/free choices, and only saves on request', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const baseGetReview = source.getReview.bind(source);
    vi.spyOn(source, 'getReview').mockImplementation(async (jobId) => {
      const review = await baseGetReview(jobId);
      return {
        ...review,
        items: review.items.slice(0, 2).map((item, index) => (index === 0
          ? { ...item, file: 'wide.jpg', width: 2000, height: 1000 }
          : { ...item, file: 'tall.jpg', width: 1200, height: 1500 })),
      };
    });
    const saveSpy = vi.spyOn(source, 'cropReviewItem');
    useStudioStore.setState({ cropAspect: 'auto' });
    renderCurate(source);

    await screen.findByTestId('review-tile-wide.jpg');
    await user.keyboard('c');

    const select = await screen.findByLabelText('裁剪比例');
    expect(select).toHaveValue('auto');
    expect(screen.getByRole('option', { name: '2:1 宽幅' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '1:2 竖幅' })).toBeInTheDocument();
    expect(screen.getByText('自动 · 2:1')).toBeInTheDocument();
    expect(screen.getAllByText('2000 × 1000').length).toBeGreaterThanOrEqual(2);

    await user.click(screen.getByRole('button', { name: '跳过 / 下一张' }));
    expect(await screen.findByText('自动 · 4:5')).toBeInTheDocument();
    expect(select).toHaveValue('auto');
    expect(screen.getAllByText('1200 × 1500').length).toBeGreaterThanOrEqual(2);
    expect(saveSpy).not.toHaveBeenCalled();

    await user.selectOptions(select, '3:4');
    expect(select).toHaveValue('3:4');
    expect(screen.queryByText(/^自动 · /)).not.toBeInTheDocument();
    expect(screen.getAllByText('1125 × 1500').length).toBeGreaterThanOrEqual(2);

    const refit = screen.getByRole('button', { name: '以当前中心重新适配' });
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
