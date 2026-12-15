import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { PackagePage } from './PackagePage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import type { StudioDataSource } from '../../api/source';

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

describe('PackagePage image paste', () => {
  it('shows the paste menu only on the dataset paste area and uploads clipboard PNG files', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const uploadSpy = vi.spyOn(source, 'uploadItems');
    stubClipboardRead([new Blob(['png-bytes'], { type: 'image/png' })]);
    renderPackage(source);

    const firstImage = await screen.findByRole('img', { name: '0030.jpg' });
    fireEvent.contextMenu(firstImage.closest('button') as HTMLElement);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    const area = document.querySelector('[data-paste-area="package"]') as HTMLElement;
    fireEvent.contextMenu(area, { clientX: 90, clientY: 130 });
    expect(await screen.findByRole('menuitem', { name: '粘贴图片' })).toBeInTheDocument();
    await user.click(screen.getByRole('menuitem', { name: '粘贴图片' }));

    await waitFor(() => expect(uploadSpy).toHaveBeenCalledTimes(1));
    expect(uploadSpy).toHaveBeenCalledWith('moonlit_anime', [expect.any(File)]);
    const uploaded = uploadSpy.mock.calls[0][1][0];
    expect(uploaded.name).toBe('clipboard.png');
    expect(uploaded.type).toBe('image/png');
    expect(await screen.findByText('已上传 1 张')).toBeInTheDocument();
  });

  it('reports an empty clipboard and disables the item without clipboard read access', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const uploadSpy = vi.spyOn(source, 'uploadItems');
    renderPackage(source);
    await screen.findByRole('img', { name: '0030.jpg' });
    const area = document.querySelector('[data-paste-area="package"]') as HTMLElement;

    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {} });
    fireEvent.contextMenu(area);
    expect(await screen.findByRole('menuitem', { name: '粘贴图片' })).toBeDisabled();
    fireEvent.keyDown(document, { key: 'Escape' });

    stubClipboardRead([]);
    fireEvent.contextMenu(area);
    await user.click(await screen.findByRole('menuitem', { name: '粘贴图片' }));
    expect(await screen.findByText('剪贴板中没有图片')).toBeInTheDocument();
    expect(uploadSpy).not.toHaveBeenCalled();
  });

  it('uploads on paste events and protects inputs, GIFs and modal dialogs', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const uploadSpy = vi.spyOn(source, 'uploadItems');
    renderPackage(source);
    await screen.findByRole('img', { name: '0030.jpg' });

    const png = new File(['package-png'], 'package.png', { type: 'image/png' });
    let accepted!: Event;
    act(() => {
      accepted = pasteEvent(window, [png]);
    });
    expect(accepted.defaultPrevented).toBe(true);
    await waitFor(() => expect(uploadSpy).toHaveBeenCalledWith('moonlit_anime', [png]));
    expect(await screen.findByText('已上传 1 张')).toBeInTheDocument();
    uploadSpy.mockClear();

    act(() => {
      pasteEvent(window, [new File(['gif'], 'anim.gif', { type: 'image/gif' })]);
    });
    expect(await screen.findByText(/没有找到可导入的图片/)).toBeInTheDocument();
    expect(uploadSpy).not.toHaveBeenCalled();

    const input = document.createElement('input');
    document.body.appendChild(input);
    let inputEvent!: Event;
    act(() => {
      inputEvent = pasteEvent(input, [new File(['input-image'], 'input.png', { type: 'image/png' })]);
    });
    expect(inputEvent.defaultPrevented).toBe(false);
    await Promise.resolve();
    expect(uploadSpy).not.toHaveBeenCalled();
    input.remove();

    const firstImage = screen.getByRole('img', { name: '0030.jpg' });
    await user.click(firstImage.closest('button') as HTMLElement);
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    let modalEvent!: Event;
    act(() => {
      modalEvent = pasteEvent(window, [new File(['modal-image'], 'modal.png', { type: 'image/png' })]);
    });
    expect(modalEvent.defaultPrevented).toBe(false);
    await Promise.resolve();
    expect(uploadSpy).not.toHaveBeenCalled();
  });
});
