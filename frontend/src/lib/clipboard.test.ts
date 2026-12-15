import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  CLIPBOARD_NO_IMAGE_MESSAGE,
  ClipboardImageError,
  clipboardDataFiles,
  clipboardImageFiles,
  clipboardUserMessage,
  copyImageUrlToClipboard,
  dataTransferFiles,
  filterSupportedImages,
  imageFilesFromDataTransfer,
  isBlankPasteTarget,
  isEditableElement,
  isSupportedImageFile,
  readClipboardFiles,
  readClipboardImageFiles,
  readImageInputFiles,
} from './clipboard';

const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

function stubClipboard(clipboard: { read?: unknown; write?: unknown }) {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: clipboard,
  });
}

class FakeClipboardItem {
  readonly types: string[];
  constructor(readonly data: Record<string, Blob>) {
    this.types = Object.keys(data);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard);
  else delete (navigator as unknown as { clipboard?: unknown }).clipboard;
});

describe('image input filtering', () => {
  it('accepts jpg/jpeg/png/webp with case-insensitive extensions and matching MIME types', () => {
    const files = [
      new File(['jpg'], 'photo.JPG', { type: 'image/jpeg' }),
      new File(['jpeg'], 'photo.JPEG', { type: 'image/jpeg' }),
      new File(['png'], 'photo.PnG', { type: 'image/png' }),
      new File(['webp'], 'photo.WebP', { type: 'image/webp' }),
      new File(['name-only'], 'legacy.jpg', { type: '' }),
      new File(['mime-only'], 'blob', { type: 'image/png' }),
    ];
    expect(files.every(isSupportedImageFile)).toBe(true);
    expect(filterSupportedImages(files)).toHaveLength(files.length);
  });

  it('rejects gif and mismatched MIME/extension combinations', () => {
    const rejected = [
      new File(['gif'], 'anim.gif', { type: 'image/gif' }),
      new File(['gif-as-png'], 'anim.gif', { type: 'image/png' }),
      new File(['png-as-jpeg'], 'photo.png', { type: 'image/jpeg' }),
      new File(['svg'], 'vector.svg', { type: 'image/svg+xml' }),
      new File(['no-extension'], 'blob', { type: 'application/octet-stream' }),
    ];
    expect(rejected.every((file) => !isSupportedImageFile(file))).toBe(true);
    expect(filterSupportedImages(rejected)).toEqual([]);
  });

  it('reads clipboardData.files first and falls back to clipboard items', () => {
    const direct = new File(['png'], 'direct.png', { type: 'image/png' });
    const fallback = new File(['jpg'], 'fallback.jpg', { type: 'image/jpeg' });

    const withFiles = {
      files: [direct],
      items: [{ kind: 'file', getAsFile: () => fallback }],
    } as unknown as Pick<DataTransfer, 'files' | 'items'>;
    expect(clipboardDataFiles(withFiles)).toEqual([direct]);

    const withItems = {
      files: [],
      items: [
        { kind: 'string', getAsFile: () => null },
        { kind: 'file', getAsFile: () => fallback },
      ],
    } as unknown as Pick<DataTransfer, 'files' | 'items'>;
    expect(clipboardDataFiles(withItems)).toEqual([fallback]);
    expect(clipboardImageFiles({ ...withItems, items: [{ kind: 'file', getAsFile: () => new File(['g'], 'x.gif', { type: 'image/gif' }) }] } as unknown as Pick<DataTransfer, 'files' | 'items'>)).toEqual([]);
  });

  it('filters dragged files and clears the file input value after filtering', () => {
    const png = new File(['png'], 'drop.png', { type: 'image/png' });
    const gif = new File(['gif'], 'drop.gif', { type: 'image/gif' });
    const transfer = { files: [png, gif] } as unknown as DataTransfer;
    expect(dataTransferFiles(transfer)).toEqual([png, gif]);
    expect(imageFilesFromDataTransfer(transfer)).toEqual([png]);

    const input = {
      files: [png, gif],
      value: 'C:\\fakepath\\drop.png',
    } as unknown as HTMLInputElement;
    const result = readImageInputFiles(input);
    expect(result.files).toEqual([png]);
    expect(result.rejected).toEqual([gif]);
    expect(input.value).toBe('');
  });
});

describe('editable and blank-target guards', () => {
  it('treats form fields and contenteditable hosts, including children, as editable', () => {
    const input = document.createElement('input');
    const textarea = document.createElement('textarea');
    const select = document.createElement('select');
    const editable = document.createElement('div');
    editable.setAttribute('contenteditable', 'true');
    const child = document.createElement('span');
    editable.appendChild(child);
    const readonly = document.createElement('div');
    readonly.setAttribute('contenteditable', 'false');

    expect(isEditableElement(input)).toBe(true);
    expect(isEditableElement(textarea)).toBe(true);
    expect(isEditableElement(select)).toBe(true);
    expect(isEditableElement(child)).toBe(true);
    expect(isEditableElement(readonly)).toBe(false);
  });

  it('only allows truly blank paste targets and blocks modals/interactive chrome', () => {
    const container = document.createElement('div');
    const blank = document.createElement('div');
    const button = document.createElement('button');
    const tile = document.createElement('div');
    tile.setAttribute('data-paste-ignore', '');
    container.append(blank, button, tile);
    document.body.appendChild(container);

    expect(isBlankPasteTarget(blank, container)).toBe(true);
    expect(isBlankPasteTarget(button, container)).toBe(false);
    expect(isBlankPasteTarget(tile, container)).toBe(false);

    const modal = document.createElement('div');
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    document.body.appendChild(modal);
    expect(isBlankPasteTarget(blank, container)).toBe(false);
    modal.remove();
    container.remove();
  });
});

describe('clipboard image read/write', () => {
  it('writes the full-resolution PNG as image/png through ClipboardItem', async () => {
    const write = vi.fn(async (_items: unknown[]) => undefined);
    stubClipboard({ write });
    vi.stubGlobal('ClipboardItem', FakeClipboardItem);
    const blob = new Blob(['png-bytes'], { type: 'image/png' });
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, blob: async () => blob }));
    vi.stubGlobal('fetch', fetchMock);

    await copyImageUrlToClipboard('/data/full/photo.jpg');

    expect(fetchMock).toHaveBeenCalledWith('/data/full/photo.jpg', { credentials: 'same-origin' });
    expect(write).toHaveBeenCalledTimes(1);
    const item = write.mock.calls[0][0][0] as unknown as FakeClipboardItem;
    expect(item.data['image/png']).toBe(blob);
  });

  it('converts non-PNG images with OffscreenCanvas before writing', async () => {
    const write = vi.fn(async (_items: unknown[]) => undefined);
    stubClipboard({ write });
    vi.stubGlobal('ClipboardItem', FakeClipboardItem);
    const drawImage = vi.fn();
    const convertMock = vi.fn(async (_options?: ImageEncodeOptions) => new Blob(['converted'], { type: 'image/png' }));
    class FakeOffscreenCanvas {
      constructor(readonly width: number, readonly height: number) {}
      getContext() { return { drawImage }; }
      convertToBlob(options: ImageEncodeOptions) { return convertMock(options); }
    }
    const close = vi.fn();
    vi.stubGlobal('createImageBitmap', vi.fn(async () => ({ width: 12, height: 8, close })));
    vi.stubGlobal('OffscreenCanvas', FakeOffscreenCanvas);
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => new Blob(['jpeg'], { type: 'image/jpeg' }),
    })));

    await copyImageUrlToClipboard('/data/full/photo.jpg');

    expect(drawImage).toHaveBeenCalled();
    expect(convertMock).toHaveBeenCalledWith({ type: 'image/png' });
    expect(close).toHaveBeenCalled();
    const item = write.mock.calls[0][0][0] as unknown as FakeClipboardItem;
    expect(item.data['image/png'].type).toBe('image/png');
  });

  it('returns readable errors for unavailable clipboard, denied permission and failed image loads', async () => {
    stubClipboard({ write: vi.fn() });
    vi.stubGlobal('ClipboardItem', undefined);
    await expect(copyImageUrlToClipboard('/photo.png')).rejects.toMatchObject({
      message: '当前浏览器不支持写入剪贴板图片',
    });

    vi.stubGlobal('ClipboardItem', FakeClipboardItem);
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404, blob: async () => new Blob([]) })));
    await expect(copyImageUrlToClipboard('/missing.png')).rejects.toMatchObject({
      message: '图片加载失败（HTTP 404），无法复制',
    });

    const write = vi.fn(async (_items: unknown[]) => {
      throw Object.assign(new Error('denied'), { name: 'NotAllowedError' });
    });
    stubClipboard({ write });
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => new Blob(['png'], { type: 'image/png' }),
    })));
    await expect(copyImageUrlToClipboard('/photo.png')).rejects.toMatchObject({
      message: '浏览器未授权写入剪贴板',
    });
    expect(clipboardUserMessage(new ClipboardImageError('无法解码图片', 'convert'), 'copy')).toBe('无法解码图片');
  });

  it('reads image files from clipboard items, filters unsupported formats and maps read permissions', async () => {
    const png = new Blob(['png'], { type: 'image/png' });
    const gif = new Blob(['gif'], { type: 'image/gif' });
    const read = vi.fn(async () => [
      {
        types: ['text/html', 'image/png', 'image/gif'],
        getType: async (type: string) => (type === 'image/gif' ? gif : png),
      },
      {
        types: ['image/gif'],
        getType: async () => gif,
      },
    ]);
    stubClipboard({ read });

    const raw = await readClipboardFiles();
    expect(raw.map((file) => file.name)).toEqual(['clipboard.png', 'clipboard.gif']);
    expect(filterSupportedImages(raw).map((file) => file.type)).toEqual(['image/png']);
    expect((await readClipboardImageFiles()).map((file) => file.name)).toEqual(['clipboard.png']);

    stubClipboard({
      read: vi.fn(async () => {
        throw Object.assign(new Error('denied'), { name: 'NotAllowedError' });
      }),
    });
    await expect(readClipboardFiles()).rejects.toMatchObject({ message: '浏览器未授权读取剪贴板' });
    expect(clipboardUserMessage({ name: 'NotFoundError' }, 'paste')).toBe(CLIPBOARD_NO_IMAGE_MESSAGE);
  });
});
