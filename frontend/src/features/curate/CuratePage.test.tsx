import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { CuratePage } from './CuratePage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';

function renderCurate(source = createPreviewDataSource()) {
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
