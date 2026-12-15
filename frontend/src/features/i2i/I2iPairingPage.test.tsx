import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { I2iPairingPage } from './I2iPairingPage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import type { DatasetDetail, I2iState } from '../../api/types';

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

function i2iImportSpy() {
  return vi.fn(async (_name: string, side: 'start' | 'end', files: File[]) => ({
    ok: true,
    side,
    imported: files.map((file) => file.name),
    skipped: {},
    errors: [],
    i2i,
  }));
}

const i2i: I2iState = {
  type: 'i2i',
  trigger: 'pair',
  edit_instruction: '',
  caption_mode: 'long',
  finalized: true,
  sides: {
    start: { total: 1, available: [{ file: 'inbox_start.png', width: 800, height: 1000 }], paired: 1, finalized: 1, captioned: 1 },
    end: { total: 1, available: [{ file: 'inbox_end.png', width: 800, height: 1000 }], paired: 1, finalized: 1, captioned: 1 },
  },
  pairs: [{
    id: '0001',
    start: 'start_a.png',
    end: 'end_a.png',
    start_width: 800,
    start_height: 1000,
    end_width: 800,
    end_height: 1000,
    start_captioned: true,
    end_captioned: true,
  }],
};

const dataset: DatasetDetail = {
  name: 'i2i_demo',
  type: 'i2i',
  built: false,
  has_raw: true,
  trigger: 'pair',
  caption_mode: 'long',
  items: [],
  i2i,
};

function renderPairing(configure?: (source: ReturnType<typeof createPreviewDataSource>) => void) {
  const source = createPreviewDataSource();
  source.getDataset = async (name) => (name === 'i2i_demo' ? dataset : Promise.reject(new Error('missing')));
  configure?.(source);
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={['/project/i2i_demo/pairs']}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/project/:name/pairs" element={<I2iPairingPage />} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
  return source;
}

describe('I2iPairingPage preview', () => {
  it('uses the shared accessible lightbox for paired images', async () => {
    const user = userEvent.setup();
    renderPairing();

    const pairImage = await screen.findByRole('button', { name: 'start_a.png' });
    expect(pairImage).toHaveAttribute('data-copy-src', '/data/raw/i2i_demo/_i2i/inbox/start/start_a.png');
    pairImage.focus();
    await user.click(pairImage);

    const dialog = await screen.findByRole('dialog', { name: 'start_a.png' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(within(dialog).getByRole('img', { name: 'start_a.png' })).toHaveAttribute(
      'src',
      '/data/raw/i2i_demo/_i2i/inbox/start/start_a.png',
    );
    expect(within(dialog).getByRole('button', { name: '关闭预览' })).toHaveFocus();

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(pairImage).toHaveFocus();

    await user.click(pairImage);
    const reopened = await screen.findByRole('dialog', { name: 'start_a.png' });
    fireEvent.click(reopened);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});

describe('I2iPairingPage image paste', () => {
  it('offers thumbnail copy and side-specific paste menus only on blank pane space', async () => {
    const user = userEvent.setup();
    const importSpy = i2iImportSpy();
    stubClipboardRead([new Blob(['png-bytes'], { type: 'image/png' })]);
    renderPairing((source) => { source.importI2iSide = importSpy as unknown as typeof source.importI2iSide; });
    await screen.findByRole('button', { name: 'start_a.png' });
    const startPane = document.querySelector('[data-i2i-pane="start"]') as HTMLElement;
    const tile = screen.getByTitle(/inbox_start\.png/);

    expect(fireEvent.contextMenu(tile)).toBe(true);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    const tileImage = within(tile).getByRole('img', { name: 'inbox_start.png' });
    fireEvent.contextMenu(tileImage);
    expect(screen.getByRole('menuitem', { name: '复制图片' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: '粘贴到 START' })).not.toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });

    fireEvent.contextMenu(startPane, { clientX: 24, clientY: 32 });
    const startPaste = await screen.findByRole('menuitem', { name: '粘贴到 START' });
    expect(screen.queryByRole('menuitem', { name: '粘贴到 END' })).not.toBeInTheDocument();
    await user.click(startPaste);
    await waitFor(() => expect(importSpy).toHaveBeenCalledTimes(1));
    expect(importSpy.mock.calls[0][1]).toBe('start');
    const importedFile = importSpy.mock.calls[0][2][0];
    expect(importedFile.name).toBe('clipboard.png');
    expect(importedFile.type).toBe('image/png');
    expect(await screen.findByText(/已导入 1 张/)).toBeInTheDocument();

    let duplicate!: Event;
    act(() => {
      duplicate = pasteEvent(window, [importedFile]);
    });
    expect(duplicate.defaultPrevented).toBe(true);
    await Promise.resolve();
    expect(importSpy).toHaveBeenCalledTimes(1);

    const endPane = document.querySelector('[data-i2i-pane="end"]') as HTMLElement;
    fireEvent.contextMenu(endPane, { clientX: 34, clientY: 44 });
    const endPaste = await screen.findByRole('menuitem', { name: '粘贴到 END' });
    await user.click(endPaste);
    await waitFor(() => expect(importSpy).toHaveBeenCalledTimes(2));
    expect(importSpy.mock.calls[1][1]).toBe('end');
  });

  it('pastes to the focused or just-right-clicked pane and ignores inputs, modals and GIFs', async () => {
    const importSpy = i2iImportSpy();
    renderPairing((source) => { source.importI2iSide = importSpy as unknown as typeof source.importI2iSide; });
    await screen.findByRole('button', { name: 'start_a.png' });
    const startPane = document.querySelector('[data-i2i-pane="start"]') as HTMLElement;
    const endPane = document.querySelector('[data-i2i-pane="end"]') as HTMLElement;

    fireEvent.pointerDown(startPane);
    startPane.focus();
    const startFile = new File(['start-image'], 'start.png', { type: 'image/png' });
    let startEvent!: Event;
    act(() => {
      startEvent = pasteEvent(window, [startFile]);
    });
    expect(startEvent.defaultPrevented).toBe(true);
    await waitFor(() => expect(importSpy).toHaveBeenCalledTimes(1));
    expect(importSpy.mock.calls[0][1]).toBe('start');
    expect(importSpy.mock.calls[0][2][0]).toBe(startFile);
    expect(await screen.findByText(/已导入 1 张/)).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole('heading', { name: 'i2i_demo' }));
    act(() => {
      pasteEvent(window, [new File(['outside'], 'outside.png', { type: 'image/png' })]);
    });
    await Promise.resolve();
    expect(importSpy).toHaveBeenCalledTimes(1);

    fireEvent.contextMenu(endPane, { clientX: 42, clientY: 50 });
    expect(await screen.findByRole('menuitem', { name: '粘贴到 END' })).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    const endFile = new File(['end-image'], 'end.png', { type: 'image/png' });
    act(() => {
      pasteEvent(window, [endFile]);
    });
    await waitFor(() => expect(importSpy).toHaveBeenCalledTimes(2));
    expect(importSpy.mock.calls[1][1]).toBe('end');
    expect(importSpy.mock.calls[1][2][0]).toBe(endFile);
    await waitFor(() => expect(screen.getAllByText(/已导入 1 张/)).toHaveLength(2));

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
    fireEvent.pointerDown(endPane);
    endPane.focus();
    act(() => {
      pasteEvent(window, [gif]);
    });
    expect(await screen.findByText(/没有找到可导入的图片/)).toBeInTheDocument();
    expect(importSpy).not.toHaveBeenCalled();

    await userEvent.setup().click(screen.getByRole('button', { name: '从已有采集' }));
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
