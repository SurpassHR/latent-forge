const EXTENSION_ALIASES: Record<string, string> = {
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  png: 'image/png',
  webp: 'image/webp',
};

export const SUPPORTED_IMAGE_MIMES = new Set(['image/jpeg', 'image/png', 'image/webp']);
export const SUPPORTED_IMAGE_LABEL = 'jpg / jpeg / png / webp';
export const IMAGE_INPUT_ACCEPT = '.jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp';
export const NO_SUPPORTED_IMAGE_MESSAGE = `没有找到可导入的图片（${SUPPORTED_IMAGE_LABEL}）`;
export const DRAG_NO_IMAGE_MESSAGE = `拖入的文件里没有图片（${SUPPORTED_IMAGE_LABEL}）`;
export const CLIPBOARD_NO_IMAGE_MESSAGE = '剪贴板中没有图片';

const INTERACTIVE_AND_CHROME_SELECTOR = [
  'button',
  'a[href]',
  'input',
  'textarea',
  'select',
  'label',
  'img',
  'video',
  'canvas',
  '[role="button"]',
  '[role="menu"]',
  '[role="dialog"]',
  '[role="toolbar"]',
  '[aria-modal="true"]',
  'header',
  'footer',
  'aside',
  'nav',
  'form',
  '[data-paste-ignore]',
  '.studio-portal',
].join(', ');

export class ClipboardImageError extends Error {
  constructor(
    message: string,
    readonly code: 'image' | 'convert' | 'unavailable' | 'permission' | 'clipboard',
    options?: { cause?: unknown },
  ) {
    super(message, options);
    this.name = 'ClipboardImageError';
  }
}

function normalizedMime(value: string | null | undefined): string {
  return (value || '').split(';', 1)[0].trim().toLowerCase();
}

function extensionOf(name: string): string {
  const match = /\.([^./\\]+)$/.exec(name.trim().toLowerCase());
  return match?.[1] || '';
}

/**
 * Accept only jpg/jpeg/png/webp. When both a MIME type and extension are
 * present they must describe the same supported family, so GIF/HEIC/AVIF
 * cannot slip through either side of the check.
 */
export function isSupportedImageFile(file: Pick<File, 'name' | 'type'>): boolean {
  const mime = normalizedMime(file.type);
  const extension = extensionOf(file.name || '');
  const extensionMime = extension ? EXTENSION_ALIASES[extension] : undefined;
  if (mime) {
    if (!SUPPORTED_IMAGE_MIMES.has(mime)) return false;
    return extension ? extensionMime === mime : true;
  }
  return Boolean(extensionMime);
}

export function filterSupportedImages(
  files: Iterable<File> | ArrayLike<File> | null | undefined,
): File[] {
  if (!files) return [];
  return Array.from(files).filter(isSupportedImageFile);
}

/** Read raw files from clipboard data, falling back to clipboard items. */
export function clipboardDataFiles(
  data: Pick<DataTransfer, 'files' | 'items'> | null | undefined,
): File[] {
  if (!data) return [];
  const direct = Array.from(data.files || []);
  if (direct.length) return direct;
  return Array.from(data.items || [])
    .filter((item) => item.kind === 'file')
    .map((item) => item.getAsFile())
    .filter((file): file is File => Boolean(file));
}

export function clipboardImageFiles(
  data: Pick<DataTransfer, 'files' | 'items'> | null | undefined,
): File[] {
  return filterSupportedImages(clipboardDataFiles(data));
}

export function dataTransferFiles(dataTransfer: DataTransfer | null | undefined): File[] {
  return Array.from(dataTransfer?.files || []);
}

export function imageFilesFromDataTransfer(dataTransfer: DataTransfer | null | undefined): File[] {
  return filterSupportedImages(dataTransferFiles(dataTransfer));
}

export interface ImageInputSelection {
  files: File[];
  rejected: File[];
}

/** Filter a file/folder picker selection and always clear its value afterward. */
export function readImageInputFiles(input: HTMLInputElement): ImageInputSelection {
  const raw = Array.from(input.files || []);
  const files: File[] = [];
  const rejected: File[] = [];
  for (const file of raw) {
    if (isSupportedImageFile(file)) files.push(file);
    else rejected.push(file);
  }
  input.value = '';
  return { files, rejected };
}

/** True for native form fields and editable host elements, including nested children. */
export function isEditableElement(target: EventTarget | Element | null | undefined): boolean {
  if (!target || typeof Element === 'undefined') return false;
  const element = target instanceof Element
    ? target
    : (target as Node).nodeType === 1
      ? target as Element
      : (target as Node).parentElement;
  if (!element || !element.closest) return false;
  if (element.closest('input, textarea, select')) return true;
  const editable = element.closest('[contenteditable]');
  if (!editable) return false;
  const value = (editable.getAttribute('contenteditable') || '').toLowerCase();
  return value !== 'false';
}

export function hasOpenModal(): boolean {
  return typeof document !== 'undefined'
    && Boolean(document.querySelector('[role="dialog"][aria-modal="true"], dialog[open]'));
}

/**
 * A paste menu only belongs to genuinely empty workspace chrome: never tiles,
 * controls, inputs, media, sidebars, page headers, portals, or modal surfaces.
 */
export function isBlankPasteTarget(
  target: EventTarget | null | undefined,
  container: Element | null | undefined,
): boolean {
  if (!container || !target || typeof Element === 'undefined') return false;
  const element = target instanceof Element ? target : (target as Node).parentElement;
  if (!element || !container.contains(element)) return false;
  if (isEditableElement(element)) return false;
  if (hasOpenModal()) return false;
  return !element.closest(INTERACTIVE_AND_CHROME_SELECTOR);
}

export function canReadClipboard(): boolean {
  return typeof navigator !== 'undefined'
    && typeof navigator.clipboard?.read === 'function';
}

export function canWriteClipboardImage(): boolean {
  return typeof navigator !== 'undefined'
    && typeof navigator.clipboard?.write === 'function'
    && typeof globalThis.ClipboardItem === 'function';
}

function clipboardErrorMessage(error: unknown, action: 'copy' | 'paste'): string {
  if (error instanceof ClipboardImageError) return error.message;
  const name = typeof error === 'object' && error && 'name' in error
    ? String((error as { name?: unknown }).name || '')
    : '';
  if (name === 'NotAllowedError' || name === 'SecurityError') {
    return action === 'copy' ? '浏览器未授权写入剪贴板' : '浏览器未授权读取剪贴板';
  }
  if (name === 'NotFoundError' && action === 'paste') return CLIPBOARD_NO_IMAGE_MESSAGE;
  return action === 'copy' ? '复制图片失败' : '读取剪贴板图片失败';
}

export function clipboardUserMessage(error: unknown, action: 'copy' | 'paste'): string {
  return clipboardErrorMessage(error, action);
}

function clipboardFileName(type: string): string {
  const mime = normalizedMime(type);
  if (mime === 'image/png') return 'clipboard.png';
  if (mime === 'image/jpeg') return 'clipboard.jpg';
  if (mime === 'image/webp') return 'clipboard.webp';
  const extension = mime.startsWith('image/') ? mime.slice(6).replace(/[^a-z0-9]+/g, '') : 'bin';
  return `clipboard.${extension || 'bin'}`;
}

/** Read every image file exposed by the async Clipboard API (unfiltered). */
export async function readClipboardFiles(): Promise<File[]> {
  if (!canReadClipboard()) {
    throw new ClipboardImageError('当前浏览器不支持读取剪贴板图片', 'unavailable');
  }
  let clipboardItems: ClipboardItems;
  try {
    clipboardItems = await navigator.clipboard.read();
  } catch (error) {
    throw new ClipboardImageError(clipboardErrorMessage(error, 'paste'), 'permission', { cause: error });
  }
  const files: File[] = [];
  for (const item of clipboardItems) {
    const imageTypes = Array.from(item.types || []).filter((type) => normalizedMime(type).startsWith('image/'));
    if (!imageTypes.length) continue;
    const preferred = ['image/png', 'image/webp', 'image/jpeg']
      .map((mime) => imageTypes.find((type) => normalizedMime(type) === mime))
      .filter((type): type is string => Boolean(type));
    const candidates = [...preferred, ...imageTypes.filter((type) => !preferred.includes(type))];
    for (const type of candidates) {
      try {
        const blob = await item.getType(type);
        if (!blob) continue;
        const mime = normalizedMime(blob.type) || normalizedMime(type);
        files.push(new File([blob], clipboardFileName(mime), { type: mime }));
        break;
      } catch {
        // A clipboard item can advertise a representation the browser cannot
        // materialize. Continue checking the remaining image types, but keep
        // only one representation per clipboard item so the same image is not
        // imported twice when several MIME encodings are offered.
      }
    }
  }
  return files;
}

export async function readClipboardImageFiles(): Promise<File[]> {
  return filterSupportedImages(await readClipboardFiles());
}

function loadImageElement(blob: Blob): Promise<{ image: HTMLImageElement; revoke: () => void }> {
  if (typeof Image === 'undefined' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return Promise.reject(new ClipboardImageError('当前环境无法解码图片', 'convert'));
  }
  const objectUrl = URL.createObjectURL(blob);
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.decoding = 'async';
    image.onload = () => resolve({
      image,
      revoke: () => URL.revokeObjectURL(objectUrl),
    });
    image.onerror = () => {
      URL.revokeObjectURL(objectUrl);
      reject(new ClipboardImageError('图片加载失败，无法转换为 PNG', 'image'));
    };
    image.src = objectUrl;
  });
}

async function encodeCanvasAsPng(bitmap: ImageBitmap | HTMLImageElement, width: number, height: number): Promise<Blob> {
  if (typeof globalThis.OffscreenCanvas === 'function' && 'convertToBlob' in globalThis.OffscreenCanvas.prototype) {
    const canvas = new OffscreenCanvas(width, height);
    const context = canvas.getContext('2d');
    if (!context) throw new ClipboardImageError('无法创建图片画布', 'convert');
    context.drawImage(bitmap, 0, 0, width, height);
    const blob = await canvas.convertToBlob({ type: 'image/png' });
    return blob.type === 'image/png' ? blob : new Blob([blob], { type: 'image/png' });
  }
  if (typeof document === 'undefined') {
    throw new ClipboardImageError('当前浏览器不支持图片转换', 'convert');
  }
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext('2d');
  if (!context) throw new ClipboardImageError('无法创建图片画布', 'convert');
  context.drawImage(bitmap, 0, 0, width, height);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (!blob) {
        reject(new ClipboardImageError('无法将图片转换为 PNG', 'convert'));
        return;
      }
      resolve(blob.type === 'image/png' ? blob : new Blob([blob], { type: 'image/png' }));
    }, 'image/png');
  });
}

export async function convertImageBlobToPng(blob: Blob): Promise<Blob> {
  if (normalizedMime(blob.type) === 'image/png') return blob;
  let bitmap: ImageBitmap | null = null;
  let loaded: { image: HTMLImageElement; revoke: () => void } | null = null;
  try {
    if (typeof globalThis.createImageBitmap === 'function') {
      try {
        bitmap = await globalThis.createImageBitmap(blob);
      } catch {
        bitmap = null;
      }
    }
    if (!bitmap) {
      loaded = await loadImageElement(blob);
    }
    const source = bitmap ?? loaded?.image;
    if (!source) throw new ClipboardImageError('无法解码图片', 'image');
    const width = source instanceof HTMLImageElement ? source.naturalWidth || source.width : source.width;
    const height = source instanceof HTMLImageElement ? source.naturalHeight || source.height : source.height;
    if (!width || !height) throw new ClipboardImageError('图片尺寸无效，无法转换', 'convert');
    return await encodeCanvasAsPng(source, width, height);
  } catch (error) {
    if (error instanceof ClipboardImageError) throw error;
    throw new ClipboardImageError('无法将图片转换为 PNG', 'convert', { cause: error });
  } finally {
    bitmap?.close();
    loaded?.revoke();
  }
}

export async function fetchImageBlob(url: string): Promise<Blob> {
  if (!url) throw new ClipboardImageError('图片地址为空，无法复制', 'image');
  let response: Response;
  try {
    response = await fetch(url, { credentials: 'same-origin' });
  } catch (error) {
    throw new ClipboardImageError('图片加载失败，无法复制', 'image', { cause: error });
  }
  if (!response.ok) {
    throw new ClipboardImageError(`图片加载失败（HTTP ${response.status}），无法复制`, 'image');
  }
  try {
    return await response.blob();
  } catch (error) {
    throw new ClipboardImageError('图片加载失败，无法复制', 'image', { cause: error });
  }
}

export async function writePngBlobToClipboard(input: Blob): Promise<void> {
  if (!canWriteClipboardImage()) {
    throw new ClipboardImageError('当前浏览器不支持写入剪贴板图片', 'unavailable');
  }
  try {
    const blob = normalizedMime(input.type) === 'image/png' ? input : await convertImageBlobToPng(input);
    const png = blob.type === 'image/png' ? blob : new Blob([blob], { type: 'image/png' });
    const item = new ClipboardItem({ 'image/png': png });
    await navigator.clipboard.write([item]);
  } catch (error) {
    if (error instanceof ClipboardImageError) throw error;
    throw new ClipboardImageError(clipboardErrorMessage(error, 'copy'), 'clipboard', { cause: error });
  }
}

export async function copyImageUrlToClipboard(url: string): Promise<void> {
  if (!canWriteClipboardImage()) {
    throw new ClipboardImageError('当前浏览器不支持写入剪贴板图片', 'unavailable');
  }
  const source = await fetchImageBlob(url);
  const png = await convertImageBlobToPng(source);
  await writePngBlobToClipboard(png);
}

export function fileBatchSignature(files: File[]): string {
  return files
    .map((file) => `${file.size}:${file.type}`)
    .sort()
    .join('|');
}
