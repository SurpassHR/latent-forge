import type {
  MaskEditMode,
  MaskEffect,
  MaskFormat,
  MaskImageItem,
  MaskPoint,
  MaskToolId,
  MaskTransform,
  MaskViewport,
} from './types';

export interface ToolMeta {
  name: string;
  color: string;
  defaultStrength: number;
  strengthLabel: string;
  action: string;
  showStrength: boolean;
  brush?: boolean;
  line?: boolean;
}

export const TOOLS: Record<MaskToolId, ToolMeta> = {
  mosaic: {
    name: '马赛克',
    color: '#a8c7fa',
    defaultStrength: 52,
    strengthLabel: '像素大小',
    action: '按住涂抹马赛克',
    showStrength: true,
    brush: true,
  },
  blur: {
    name: '高斯模糊',
    color: '#8ab4f8',
    defaultStrength: 48,
    strengthLabel: '模糊半径',
    action: '按住涂抹模糊',
    showStrength: true,
    brush: true,
  },
  heart: {
    name: '心形贴纸',
    color: '#ff0000',
    defaultStrength: 80,
    strengthLabel: '贴纸大小',
    action: '框出贴纸范围',
    showStrength: false,
  },
  bar: {
    name: '条带',
    color: '#000000',
    defaultStrength: 100,
    strengthLabel: '粗细',
    action: '拖出一条直线条带',
    showStrength: false,
    line: true,
  },
  eraser: {
    name: '橡皮',
    color: '#f4f6f3',
    defaultStrength: 100,
    strengthLabel: '擦除强度',
    action: '按住擦除已有打码',
    showStrength: false,
    brush: true,
  },
};

export const HEART_PALETTE = [
  { color: '#ff0000', name: '红' },
  { color: '#ff8000', name: '橙' },
  { color: '#ffff00', name: '黄' },
  { color: '#00c853', name: '绿' },
  { color: '#00bcd4', name: '青' },
  { color: '#2962ff', name: '蓝' },
  { color: '#8e24aa', name: '紫' },
  { color: '#000000', name: '黑' },
  { color: '#ffffff', name: '白' },
];

export const TOOL_KEYS: Record<string, MaskToolId> = {
  m: 'mosaic',
  1: 'mosaic',
  g: 'blur',
  2: 'blur',
  h: 'heart',
  3: 'heart',
  r: 'bar',
  4: 'bar',
  e: 'eraser',
  5: 'eraser',
};

/** Photoshop-style mode shortcuts: B = brush, V = move/cursor. */
export const MODE_KEYS: Record<string, MaskEditMode> = {
  b: 'brush',
  v: 'cursor',
};

export const MIN_REGION_PIXELS = 6;
export const BRUSH_SIZE_MIN = 10;
export const BRUSH_SIZE_MAX = 140;
export const BAR_WIDTH_MIN = 1;
export const BAR_WIDTH_MAX = 140;
export const MIN_BAR_HIT_WIDTH = 8;
export const MIN_BAR_SELECTION_HEIGHT = 16;
export const OVERLAY_ACCENT = '#a8c7fa';
export const IMAGE_EXTENSION = /\.(avif|bmp|gif|jpe?g|png|svg|webp)$/i;

let idSeed = 0;

export function uid(prefix: string): string {
  idSeed += 1;
  return `${prefix}-${Date.now().toString(36)}-${idSeed.toString(36)}`;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export const MOSAIC_OPACITY_MIN = 10;
export const MOSAIC_OPACITY_MAX = 100;

export function effectOpacity(effect: MaskEffect): number {
  const raw = Number(effect.opacity);
  if (!Number.isFinite(raw)) return 1;
  return clamp(raw, 0, 100) / 100;
}

export function supportsEffectOpacity(effect: MaskEffect): boolean {
  return effect.type === 'mosaic' || effect.type === 'blur' || effect.type === 'bar';
}

export function naturalCompare(a: string, b: string): number {
  return String(a).localeCompare(String(b), 'zh-CN', {
    numeric: true,
    sensitivity: 'base',
  });
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatDimensions(width: number, height: number): string {
  if (!width || !height) return '—';
  return `${width.toLocaleString('zh-CN')} × ${height.toLocaleString('zh-CN')}`;
}

export function normalizeHexColor(value: unknown, fallback = '#ff0000'): string {
  if (typeof value !== 'string') return fallback;
  let color = value.trim();
  if (/^#[0-9a-f]{3}$/i.test(color)) {
    color = `#${color[1]}${color[1]}${color[2]}${color[2]}${color[3]}${color[3]}`;
  }
  return /^#[0-9a-f]{6}$/i.test(color) ? color.toLowerCase() : fallback;
}

export function hexToRgb(hex: string): { r: number; g: number; b: number } {
  const value = normalizeHexColor(hex);
  return {
    r: Number.parseInt(value.slice(1, 3), 16),
    g: Number.parseInt(value.slice(3, 5), 16),
    b: Number.parseInt(value.slice(5, 7), 16),
  };
}

export function rgbToHex(red: number, green: number, blue: number): string {
  const toHex = (value: number) =>
    clamp(Math.round(value), 0, 255).toString(16).padStart(2, '0');
  return `#${toHex(red)}${toHex(green)}${toHex(blue)}`;
}

export function mixHexColor(base: string, target: string, amount: number): string {
  const a = hexToRgb(base);
  const b = hexToRgb(target);
  const weight = clamp(amount, 0, 1);
  return rgbToHex(
    a.r + (b.r - a.r) * weight,
    a.g + (b.g - a.g) * weight,
    a.b + (b.b - a.b) * weight
  );
}

export function contrastTextColor(background: string): string {
  const { r, g, b } = hexToRgb(background);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b < 128 ? '#f4f6f3' : '#202526';
}

export function hslToHex(hue: number, saturation: number, lightness: number): string {
  const h = ((hue % 360) + 360) % 360;
  const s = clamp(saturation, 0, 100) / 100;
  const l = clamp(lightness, 0, 100) / 100;
  const chroma = (1 - Math.abs(2 * l - 1)) * s;
  const section = h / 60;
  const x = chroma * (1 - Math.abs((section % 2) - 1));
  let red = 0;
  let green = 0;
  let blue = 0;
  if (section < 1) [red, green, blue] = [chroma, x, 0];
  else if (section < 2) [red, green, blue] = [x, chroma, 0];
  else if (section < 3) [red, green, blue] = [0, chroma, x];
  else if (section < 4) [red, green, blue] = [0, x, chroma];
  else if (section < 5) [red, green, blue] = [x, 0, chroma];
  else [red, green, blue] = [chroma, 0, x];
  const m = l - chroma / 2;
  return rgbToHex((red + m) * 255, (green + m) * 255, (blue + m) * 255);
}

export function randomColor(avoidHue: number | null = null): { hex: string; hue: number } {
  let hue = Math.floor(Math.random() * 360);
  if (avoidHue !== null) {
    const difference = Math.min(
      Math.abs(hue - avoidHue),
      360 - Math.abs(hue - avoidHue)
    );
    if (difference < 52) {
      hue = (avoidHue + 96 + Math.floor(Math.random() * 168)) % 360;
    }
  }
  const saturation = 68 + Math.floor(Math.random() * 20);
  const lightness = 58 + Math.floor(Math.random() * 10);
  return { hex: hslToHex(hue, saturation, lightness), hue };
}

export function cloneEffects(effects: MaskEffect[]): MaskEffect[] {
  return effects.map((effect) => {
    const copy: MaskEffect = { ...effect };
    if (effect.points) copy.points = effect.points.map((point) => ({ ...point }));
    if (effect.transform) copy.transform = { ...effect.transform };
    if (effect.start) copy.start = { ...effect.start };
    if (effect.end) copy.end = { ...effect.end };
    return copy;
  });
}

export function isColorableType(type: string): boolean {
  return type === 'heart' || type === 'bar';
}

export function isColorableEffect(effect: MaskEffect | null | undefined): boolean {
  return Boolean(effect && isColorableType(effect.type));
}

export function isBrushEffect(effect: MaskEffect | null | undefined): boolean {
  return Boolean(
    effect &&
      (effect.type === 'mosaic' ||
        effect.type === 'blur' ||
        effect.type === 'eraser') &&
      effect.mode === 'brush' &&
      Array.isArray(effect.points) &&
      effect.points.length > 0
  );
}

export function isEditableEffect(effect: MaskEffect | null | undefined): boolean {
  if (!effect) return false;
  if (isBrushEffect(effect)) return true;
  if (effect.type === 'heart') {
    return ['x', 'y', 'w', 'h'].every(
      (key) => typeof effect[key as keyof MaskEffect] === 'number'
    );
  }
  if (effect.type === 'bar') {
    if (effect.mode === 'line') return Boolean(effect.start && effect.end);
    return ['x', 'y', 'w', 'h'].every(
      (key) => typeof effect[key as keyof MaskEffect] === 'number'
    );
  }
  return false;
}

export function isRestorableEffect(effect: unknown): effect is MaskEffect {
  if (!effect || typeof effect !== 'object') return false;
  const candidate = effect as Partial<MaskEffect>;
  if (typeof candidate.id !== 'string' || !candidate.type || !TOOLS[candidate.type]) {
    return false;
  }
  if (candidate.points !== undefined && !Array.isArray(candidate.points)) return false;
  return true;
}

export function restoredEffects(value: unknown): MaskEffect[] {
  if (!Array.isArray(value)) return [];
  return value.filter(isRestorableEffect).map((effect) => {
    const copy: MaskEffect = { ...effect };
    if (Array.isArray(effect.points)) {
      copy.points = effect.points
        .filter(
          (point): point is MaskPoint =>
            Boolean(point && typeof point === 'object')
        )
        .map((point) => ({ ...point }));
    }
    if (effect.transform && typeof effect.transform === 'object') {
      copy.transform = { ...effect.transform };
    } else if (effect.transform !== undefined) {
      delete copy.transform;
    }
    if (typeof effect.opacity === 'number' && Number.isFinite(effect.opacity)) {
      copy.opacity = clamp(effect.opacity, 0, 100);
    } else {
      delete copy.opacity;
    }
    return copy;
  });
}

export function formatTimestamp(date = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  return (
    [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('') +
    '-' +
    [pad(date.getHours()), pad(date.getMinutes()), pad(date.getSeconds())].join('')
  );
}

export function cleanCollectionName(value: string): string {
  return (
    String(value || 'mask_desk')
      .trim()
      .replace(/[\\/]+/g, '_')
      .replace(/\s+/g, ' ') || 'mask_desk'
  );
}

export function defaultMaskedCollectionName(
  sourceName: string,
  date = new Date()
): string {
  return `${cleanCollectionName(sourceName)}_masked_${formatTimestamp(date)}`;
}

export function collectionPathLabel(
  collectionId: string | null | undefined,
  collections: Array<{ id: string; name: string; parentId?: string | null }>
): string {
  if (!collectionId) return '根';
  const byId = new Map(collections.map((collection) => [collection.id, collection]));
  const segments: string[] = [];
  const visited = new Set<string>();
  let current = byId.get(collectionId);
  while (current) {
    if (visited.has(current.id)) break;
    visited.add(current.id);
    segments.unshift(current.name);
    current = current.parentId ? byId.get(current.parentId) : undefined;
  }
  return ['根', ...segments].join(' / ');
}

export function uniqueLocalCollectionName(
  name: string,
  parentId: string | null,
  collections: Array<{ name: string; parentId?: string | null; trashed?: boolean }>
): string {
  const siblings = new Set(
    collections
      .filter(
        (collection) =>
          !collection.trashed && (collection.parentId || null) === (parentId || null)
      )
      .map((collection) => collection.name)
  );
  if (!siblings.has(name)) return name;
  const stamped = /^(.*_masked_\d{8}-\d{6})(?:-(\d+))?$/.exec(name);
  let counter = stamped ? Number(stamped[2] || 1) + 1 : 2;
  let candidate = stamped
    ? `${stamped[1]}-${counter}`
    : `${name}-${formatTimestamp()}`;
  while (siblings.has(candidate)) {
    counter += 1;
    candidate = stamped
      ? `${stamped[1]}-${counter}`
      : `${name}-${formatTimestamp()}-${counter}`;
  }
  return candidate;
}

export function imageMimeForFilename(filename: string): string {
  const extension = String(filename || '')
    .toLowerCase()
    .match(/\.([a-z0-9]+)$/)?.[1];
  const map: Record<string, string> = {
    avif: 'image/avif',
    bmp: 'image/bmp',
    gif: 'image/gif',
    jpeg: 'image/jpeg',
    jpg: 'image/jpeg',
    png: 'image/png',
    svg: 'image/svg+xml',
    webp: 'image/webp',
  };
  return (extension && map[extension]) || 'image/png';
}

export function ensureImageFilename(name: string, mimeType?: string | null): string {
  const clean = String(name || 'image').replace(/[\\/]/g, '_').trim() || 'image';
  if (/\.[a-z0-9]+$/i.test(clean)) return clean;
  const mime = String(mimeType || '').toLowerCase();
  const extension =
    mime === 'image/jpeg'
      ? 'jpg'
      : mime === 'image/svg+xml'
        ? 'svg'
        : mime.startsWith('image/')
          ? mime.slice('image/'.length).replace('+xml', '')
          : 'png';
  return `${clean}.${extension || 'png'}`;
}

export function isImageFile(file: File): boolean {
  return Boolean(
    file && (file.type.startsWith('image/') || IMAGE_EXTENSION.test(file.name || ''))
  );
}

export function outputExtension(format: MaskFormat): string {
  return format === 'image/jpeg' ? 'jpg' : 'png';
}

export function outputName(item: { name: string }, format: MaskFormat): string {
  const rawBase = (item.name || 'image').replace(/\.[^.]+$/, '') || 'image';
  const base = rawBase.replace(/-masked$/i, '') || rawBase;
  return `${base}-masked.${outputExtension(format)}`;
}

export function uniqueOutputNames(
  items: Array<{ name: string }>,
  format: MaskFormat
): string[] {
  const used = new Map<string, number>();
  return items.map((item) => {
    const proposed = outputName(item, format);
    const count = used.get(proposed) || 0;
    used.set(proposed, count + 1);
    if (count === 0) return proposed;
    const dot = proposed.lastIndexOf('.');
    return `${proposed.slice(0, dot)}-${count + 1}${proposed.slice(dot)}`;
  });
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let index = 0; index < 256; index += 1) {
    let value = index;
    for (let bit = 0; bit < 8; bit += 1) {
      value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
    }
    table[index] = value >>> 0;
  }
  return table;
})();

export function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff;
  for (let index = 0; index < bytes.length; index += 1) {
    crc = CRC_TABLE[(crc ^ bytes[index]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

export function dosDateTime(date: Date): { dosTime: number; dosDate: number } {
  const year = Math.max(1980, date.getFullYear());
  const dosTime =
    (date.getHours() << 11) |
    (date.getMinutes() << 5) |
    Math.floor(date.getSeconds() / 2);
  const dosDate =
    ((year - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate();
  return { dosTime, dosDate };
}

export function makeZip(entries: Array<{ name: string; data: Uint8Array }>): Blob {
  const encoder = new TextEncoder();
  const localChunks: Uint8Array[] = [];
  const centralChunks: Uint8Array[] = [];
  const now = new Date();
  const { dosTime, dosDate } = dosDateTime(now);
  let localOffset = 0;

  for (const entry of entries) {
    const nameBytes = encoder.encode(entry.name);
    const data = entry.data;
    const checksum = crc32(data);
    const localHeader = new Uint8Array(30 + nameBytes.length);
    const localView = new DataView(localHeader.buffer);
    localView.setUint32(0, 0x04034b50, true);
    localView.setUint16(4, 20, true);
    localView.setUint16(6, 0x0800, true);
    localView.setUint16(8, 0, true);
    localView.setUint16(10, dosTime, true);
    localView.setUint16(12, dosDate, true);
    localView.setUint32(14, checksum, true);
    localView.setUint32(18, data.length, true);
    localView.setUint32(22, data.length, true);
    localView.setUint16(26, nameBytes.length, true);
    localView.setUint16(28, 0, true);
    localHeader.set(nameBytes, 30);
    localChunks.push(localHeader, data);

    const centralHeader = new Uint8Array(46 + nameBytes.length);
    const centralView = new DataView(centralHeader.buffer);
    centralView.setUint32(0, 0x02014b50, true);
    centralView.setUint16(4, 20, true);
    centralView.setUint16(6, 20, true);
    centralView.setUint16(8, 0x0800, true);
    centralView.setUint16(10, 0, true);
    centralView.setUint16(12, dosTime, true);
    centralView.setUint16(14, dosDate, true);
    centralView.setUint32(16, checksum, true);
    centralView.setUint32(20, data.length, true);
    centralView.setUint32(24, data.length, true);
    centralView.setUint16(28, nameBytes.length, true);
    centralView.setUint16(30, 0, true);
    centralView.setUint16(32, 0, true);
    centralView.setUint16(34, 0, true);
    centralView.setUint16(36, 0, true);
    centralView.setUint32(38, 0, true);
    centralView.setUint32(42, localOffset, true);
    centralHeader.set(nameBytes, 46);
    centralChunks.push(centralHeader);

    localOffset += localHeader.length + data.length;
  }

  const centralSize = centralChunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const endRecord = new Uint8Array(22);
  const endView = new DataView(endRecord.buffer);
  endView.setUint32(0, 0x06054b50, true);
  endView.setUint16(4, 0, true);
  endView.setUint16(6, 0, true);
  endView.setUint16(8, entries.length, true);
  endView.setUint16(10, entries.length, true);
  endView.setUint32(12, centralSize, true);
  endView.setUint32(16, localOffset, true);
  endView.setUint16(20, 0, true);

  return new Blob([...localChunks, ...centralChunks, endRecord], {
    type: 'application/zip',
  });
}

export function downloadBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.style.display = 'none';
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
}

export function canvasToBlob(canvas: HTMLCanvasElement, format: MaskFormat): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (blob) resolve(blob);
        else reject(new Error('无法生成图片文件'));
      },
      format,
      format === 'image/jpeg' ? 0.92 : undefined
    );
  });
}

// -- Geometry & rendering ----------------------------------------------------

export interface BrushGeometry {
  radiusPx: number;
  center: MaskPoint;
  halfWidth: number;
  halfHeight: number;
  scaleX: number;
  scaleY: number;
  rotation: number;
  ux: MaskPoint;
  uy: MaskPoint;
  basePoints: MaskPoint[];
  toWorld(localX: number, localY: number): MaskPoint;
}

export interface RectGeometry {
  center: MaskPoint;
  halfWidth: number;
  halfHeight: number;
  scaleX: number;
  scaleY: number;
  rotation: number;
  ux: MaskPoint;
  uy: MaskPoint;
  radiusPx?: number;
  basePoints?: MaskPoint[];
  toWorld(localX: number, localY: number): MaskPoint;
}

export type EffectGeometry = BrushGeometry | RectGeometry;

export interface TransformHandle {
  id: string;
  x: number;
  y: number;
}

export interface TransformFrame {
  geom: EffectGeometry;
  frameHalfHeight: number;
  center: MaskPoint;
  handles: TransformHandle[];
  rotate: MaskPoint;
  stemAnchor: MaskPoint;
  corners: MaskPoint[];
}

export interface TransformHit {
  kind: 'move' | 'rotate' | 'resize';
  handle?: string;
  cursor: string;
}

export function heartPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number
): void {
  const centerX = x + width * 0.5;
  ctx.beginPath();
  ctx.moveTo(centerX, y + height);
  ctx.bezierCurveTo(
    x + width * 0.08,
    y + height * 0.72,
    x,
    y + height * 0.22,
    x + width * 0.2,
    y + height * 0.11
  );
  ctx.bezierCurveTo(
    x + width * 0.38,
    y + height * 0.01,
    centerX,
    y + height * 0.15,
    centerX,
    y + height * 0.29
  );
  ctx.bezierCurveTo(
    centerX,
    y + height * 0.15,
    x + width * 0.62,
    y + height * 0.01,
    x + width * 0.8,
    y + height * 0.11
  );
  ctx.bezierCurveTo(
    x + width,
    y + height * 0.22,
    x + width * 0.92,
    y + height * 0.72,
    centerX,
    y + height
  );
  ctx.closePath();
}

export function drawPixelBrushPath(
  ctx: CanvasRenderingContext2D,
  points: MaskPoint[],
  radiusPx: number
): void {
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.lineWidth = Math.max(1, radiusPx * 2);
  if (points.length === 1) {
    ctx.beginPath();
    ctx.arc(points[0].x, points[0].y, Math.max(0.5, radiusPx), 0, Math.PI * 2);
    ctx.fill();
    return;
  }
  ctx.beginPath();
  ctx.moveTo(points[0].x, points[0].y);
  for (let index = 1; index < points.length; index += 1) {
    ctx.lineTo(points[index].x, points[index].y);
  }
  ctx.stroke();
}

function getBrushBaseMetrics(
  effect: MaskEffect,
  view: MaskViewport
): {
  radiusPx: number;
  center: MaskPoint;
  halfWidth: number;
  halfHeight: number;
  basePoints: MaskPoint[];
} {
  const radiusPx = Math.max(0.75, (effect.radius ?? 0) * view.width);
  const rawPoints = (effect.points || []).map((point) => ({
    x: point.x * view.width,
    y: point.y * view.height,
  }));
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const point of rawPoints) {
    minX = Math.min(minX, point.x - radiusPx);
    minY = Math.min(minY, point.y - radiusPx);
    maxX = Math.max(maxX, point.x + radiusPx);
    maxY = Math.max(maxY, point.y + radiusPx);
  }
  if (rawPoints.length === 0) {
    minX = 0;
    minY = 0;
    maxX = 0;
    maxY = 0;
  }
  const center = { x: (minX + maxX) / 2, y: (minY + maxY) / 2 };
  return {
    radiusPx,
    center,
    halfWidth: Math.max(0, (maxX - minX) / 2),
    halfHeight: Math.max(0, (maxY - minY) / 2),
    basePoints: rawPoints.map((point) => ({
      x: point.x - center.x,
      y: point.y - center.y,
    })),
  };
}

export function createBrushTransform(
  effect: MaskEffect,
  view: MaskViewport
): MaskTransform {
  const base = getBrushBaseMetrics(effect, view);
  return {
    centerX: base.center.x / view.width,
    centerY: base.center.y / view.height,
    scaleX: 1,
    scaleY: 1,
    rotation: 0,
  };
}

export function createRectTransform(effect: MaskEffect): MaskTransform {
  const x = effect.x ?? 0;
  const y = effect.y ?? 0;
  const w = effect.w ?? 0;
  const h = effect.h ?? 0;
  return {
    centerX: x + w / 2,
    centerY: y + h / 2,
    scaleX: 1,
    scaleY: 1,
    rotation: 0,
  };
}

export function createBarTransform(
  effect: MaskEffect,
  view: MaskViewport
): MaskTransform {
  const start = effect.start || { x: 0, y: 0 };
  const end = effect.end || { x: 0, y: 0 };
  const startX = start.x * view.width;
  const startY = start.y * view.height;
  const endX = end.x * view.width;
  const endY = end.y * view.height;
  return {
    centerX: (start.x + end.x) / 2,
    centerY: (start.y + end.y) / 2,
    scaleX: 1,
    scaleY: 1,
    rotation: Math.atan2(endY - startY, endX - startX),
  };
}

function ensureEffectTransform(
  effect: MaskEffect,
  view: MaskViewport
): MaskTransform {
  if (!effect.transform) {
    if (isBrushEffect(effect)) effect.transform = createBrushTransform(effect, view);
    else if (effect.type === 'heart') effect.transform = createRectTransform(effect);
    else if (effect.type === 'bar') {
      effect.transform =
        effect.mode === 'line'
          ? createBarTransform(effect, view)
          : createRectTransform(effect);
    }
  }
  return (
    effect.transform || {
      centerX: 0,
      centerY: 0,
      scaleX: 1,
      scaleY: 1,
      rotation: 0,
    }
  );
}

export function getBrushGeometry(
  effect: MaskEffect,
  view: MaskViewport
): BrushGeometry {
  const base = getBrushBaseMetrics(effect, view);
  const fallback: MaskTransform = {
    centerX: base.center.x / Math.max(1, view.width),
    centerY: base.center.y / Math.max(1, view.height),
    scaleX: 1,
    scaleY: 1,
    rotation: 0,
  };
  const transform = effect.transform || fallback;
  const scaleX =
    Number.isFinite(transform.scaleX) && transform.scaleX > 0 ? transform.scaleX : 1;
  const scaleY =
    Number.isFinite(transform.scaleY) && transform.scaleY > 0 ? transform.scaleY : 1;
  const rotation = Number.isFinite(transform.rotation) ? transform.rotation : 0;
  const center = {
    x:
      (Number.isFinite(transform.centerX) ? transform.centerX : fallback.centerX) *
      view.width,
    y:
      (Number.isFinite(transform.centerY) ? transform.centerY : fallback.centerY) *
      view.height,
  };
  const cos = Math.cos(rotation);
  const sin = Math.sin(rotation);
  const ux = { x: cos, y: sin };
  const uy = { x: -sin, y: cos };
  return {
    ...base,
    center,
    scaleX,
    scaleY,
    rotation,
    ux,
    uy,
    toWorld(localX: number, localY: number): MaskPoint {
      return {
        x: center.x + ux.x * localX * scaleX + uy.x * localY * scaleY,
        y: center.y + ux.y * localX * scaleX + uy.y * localY * scaleY,
      };
    },
  };
}

export function getRectGeometry(
  effect: MaskEffect,
  view: MaskViewport
): RectGeometry {
  const x = effect.x ?? 0;
  const y = effect.y ?? 0;
  const w = effect.w ?? 0;
  const h = effect.h ?? 0;
  const fallback: MaskTransform = {
    centerX: x + w / 2,
    centerY: y + h / 2,
    scaleX: 1,
    scaleY: 1,
    rotation: 0,
  };
  const transform = effect.transform || fallback;
  const scaleX =
    Number.isFinite(transform.scaleX) && transform.scaleX > 0 ? transform.scaleX : 1;
  const scaleY =
    Number.isFinite(transform.scaleY) && transform.scaleY > 0 ? transform.scaleY : 1;
  const rotation = Number.isFinite(transform.rotation) ? transform.rotation : 0;
  const center = {
    x:
      (Number.isFinite(transform.centerX) ? transform.centerX : fallback.centerX) *
      view.width,
    y:
      (Number.isFinite(transform.centerY) ? transform.centerY : fallback.centerY) *
      view.height,
  };
  const cos = Math.cos(rotation);
  const sin = Math.sin(rotation);
  const ux = { x: cos, y: sin };
  const uy = { x: -sin, y: cos };
  return {
    center,
    halfWidth: Math.max(0, (w * view.width) / 2),
    halfHeight: Math.max(0, (h * view.height) / 2),
    scaleX,
    scaleY,
    rotation,
    ux,
    uy,
    toWorld(localX: number, localY: number): MaskPoint {
      return {
        x: center.x + ux.x * localX * scaleX + uy.x * localY * scaleY,
        y: center.y + ux.y * localX * scaleX + uy.y * localY * scaleY,
      };
    },
  };
}

export function getBarGeometry(
  effect: MaskEffect,
  view: MaskViewport
): RectGeometry {
  const startNorm = effect.start || { x: 0, y: 0 };
  const endNorm = effect.end || { x: 0, y: 0 };
  const start = { x: startNorm.x * view.width, y: startNorm.y * view.height };
  const end = { x: endNorm.x * view.width, y: endNorm.y * view.height };
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const fallback: MaskTransform = {
    centerX: (startNorm.x + endNorm.x) / 2,
    centerY: (startNorm.y + endNorm.y) / 2,
    scaleX: 1,
    scaleY: 1,
    rotation: Math.atan2(dy, dx),
  };
  const transform = effect.transform || fallback;
  const scaleX =
    Number.isFinite(transform.scaleX) && transform.scaleX > 0 ? transform.scaleX : 1;
  const scaleY =
    Number.isFinite(transform.scaleY) && transform.scaleY > 0 ? transform.scaleY : 1;
  const rotation = Number.isFinite(transform.rotation)
    ? transform.rotation
    : fallback.rotation;
  const center = {
    x:
      (Number.isFinite(transform.centerX) ? transform.centerX : fallback.centerX) *
      view.width,
    y:
      (Number.isFinite(transform.centerY) ? transform.centerY : fallback.centerY) *
      view.height,
  };
  const cos = Math.cos(rotation);
  const sin = Math.sin(rotation);
  const ux = { x: cos, y: sin };
  const uy = { x: -sin, y: cos };
  return {
    center,
    halfWidth: Math.max(0, Math.hypot(dx, dy) / 2),
    halfHeight: Math.max(0, ((effect.width ?? 0) * view.width) / 2),
    scaleX,
    scaleY,
    rotation,
    ux,
    uy,
    toWorld(localX: number, localY: number): MaskPoint {
      return {
        x: center.x + ux.x * localX * scaleX + uy.x * localY * scaleY,
        y: center.y + ux.y * localX * scaleX + uy.y * localY * scaleY,
      };
    },
  };
}

export function getEffectGeometry(
  effect: MaskEffect,
  view: MaskViewport
): EffectGeometry | null {
  if (isBrushEffect(effect)) return getBrushGeometry(effect, view);
  if (effect.type === 'heart') return getRectGeometry(effect, view);
  if (effect.type === 'bar' && effect.mode === 'line') return getBarGeometry(effect, view);
  if (effect.type === 'bar') return getRectGeometry(effect, view);
  return null;
}

export function getTransformFrame(
  effect: MaskEffect,
  view: MaskViewport,
  surface?: { width: number; height: number }
): TransformFrame | null {
  const geom = getEffectGeometry(effect, view);
  if (!geom) return null;
  const offsetX = view.x;
  const offsetY = view.y;
  const isLineBar = effect.type === 'bar' && effect.mode === 'line';
  const displayedHalfHeight = geom.halfHeight * geom.scaleY;
  const frameHalfHeight =
    isLineBar &&
    displayedHalfHeight * 2 < MIN_BAR_SELECTION_HEIGHT
      ? MIN_BAR_SELECTION_HEIGHT / 2 / geom.scaleY
      : geom.halfHeight;
  const toScreen = (localX: number, localY: number): MaskPoint => {
    const point = geom.toWorld(localX, localY);
    return { x: offsetX + point.x, y: offsetY + point.y };
  };
  const handleDefs = [
    { id: 'nw', x: -1, y: -1 },
    { id: 'n', x: 0, y: -1 },
    { id: 'ne', x: 1, y: -1 },
    { id: 'e', x: 1, y: 0 },
    { id: 'se', x: 1, y: 1 },
    { id: 's', x: 0, y: 1 },
    { id: 'sw', x: -1, y: 1 },
    { id: 'w', x: -1, y: 0 },
  ];
  const handles = handleDefs.map((handle) => ({
    ...handle,
    ...toScreen(handle.x * geom.halfWidth, handle.y * frameHalfHeight),
  }));
  const center = { x: offsetX + geom.center.x, y: offsetY + geom.center.y };
  const topCenter = toScreen(0, -frameHalfHeight);
  const bottomCenter = toScreen(0, frameHalfHeight);
  const rotateOffset = frameHalfHeight * geom.scaleY + 24;
  const topRotate = {
    x: center.x - geom.uy.x * rotateOffset,
    y: center.y - geom.uy.y * rotateOffset,
  };
  const bottomRotate = {
    x: center.x + geom.uy.x * rotateOffset,
    y: center.y + geom.uy.y * rotateOffset,
  };
  const boundsWidth = surface?.width || view.x * 2 + view.width;
  const boundsHeight = surface?.height || view.y * 2 + view.height;
  const margin = 12;
  const insideBounds = (point: MaskPoint) =>
    point.x >= margin &&
    point.x <= Math.max(margin, boundsWidth - margin) &&
    point.y >= margin &&
    point.y <= Math.max(margin, boundsHeight - margin);
  const useBottom = !insideBounds(topRotate) && insideBounds(bottomRotate);
  const rawRotate = useBottom ? bottomRotate : topRotate;
  const rotate = {
    x: clamp(rawRotate.x, margin, Math.max(margin, boundsWidth - margin)),
    y: clamp(rawRotate.y, margin, Math.max(margin, boundsHeight - margin)),
  };
  return {
    geom,
    frameHalfHeight,
    center,
    handles,
    rotate,
    stemAnchor: useBottom ? bottomCenter : topCenter,
    corners: [
      toScreen(-geom.halfWidth, -frameHalfHeight),
      toScreen(geom.halfWidth, -frameHalfHeight),
      toScreen(geom.halfWidth, frameHalfHeight),
      toScreen(-geom.halfWidth, frameHalfHeight),
    ],
  };
}

export function toTransformLocal(
  geom: EffectGeometry,
  cssX: number,
  cssY: number,
  view: MaskViewport
): MaskPoint {
  const dx = cssX - (view.x + geom.center.x);
  const dy = cssY - (view.y + geom.center.y);
  return {
    x: (dx * geom.ux.x + dy * geom.ux.y) / geom.scaleX,
    y: (dx * geom.uy.x + dy * geom.uy.y) / geom.scaleY,
  };
}

export function resizeCursorForHandle(
  handle: MaskPoint,
  frame: TransformFrame
): string {
  const angle = Math.atan2(handle.y - frame.center.y, handle.x - frame.center.x);
  const degrees = (((angle * 180) / Math.PI) % 180 + 180) % 180;
  if (degrees < 22.5 || degrees >= 157.5) return 'ew-resize';
  if (degrees < 67.5) return 'nwse-resize';
  if (degrees < 112.5) return 'ns-resize';
  return 'nesw-resize';
}

export function hitTestTransform(
  effect: MaskEffect,
  cssX: number,
  cssY: number,
  view: MaskViewport,
  surface?: { width: number; height: number }
): TransformHit | null {
  const frame = getTransformFrame(effect, view, surface);
  if (!frame) return null;
  if (Math.hypot(cssX - frame.rotate.x, cssY - frame.rotate.y) <= 11) {
    return { kind: 'rotate', cursor: 'grab' };
  }
  const isThinLineBar =
    effect.type === 'bar' &&
    effect.mode === 'line' &&
    frame.geom.halfHeight * frame.geom.scaleY * 2 < MIN_BAR_SELECTION_HEIGHT;
  if (isThinLineBar) {
    const local = toTransformLocal(frame.geom, cssX, cssY, view);
    const scaledX = local.x * frame.geom.scaleX;
    const scaledY = local.y * frame.geom.scaleY;
    const halfWidth = frame.geom.halfWidth * frame.geom.scaleX;
    const halfHeight = frame.geom.halfHeight * frame.geom.scaleY;
    const bodyHalfHeight = Math.max(halfHeight + 2, MIN_BAR_HIT_WIDTH / 2);
    const endInset = Math.min(10, halfWidth * 0.25);
    if (
      Math.abs(scaledX) <= Math.max(0, halfWidth - endInset) &&
      Math.abs(scaledY) <= bodyHalfHeight
    ) {
      return { kind: 'move', cursor: 'move' };
    }
  }
  let nearestHandle: TransformHandle | null = null;
  let nearestDistance = 9;
  for (const handle of frame.handles) {
    const distance = Math.hypot(cssX - handle.x, cssY - handle.y);
    if (distance < nearestDistance) {
      nearestDistance = distance;
      nearestHandle = handle;
    }
  }
  if (nearestHandle) {
    return {
      kind: 'resize',
      handle: nearestHandle.id,
      cursor: resizeCursorForHandle(nearestHandle, frame),
    };
  }
  const local = toTransformLocal(frame.geom, cssX, cssY, view);
  if (
    Math.abs(local.x) <= frame.geom.halfWidth &&
    Math.abs(local.y) <= frame.frameHalfHeight
  ) {
    return { kind: 'move', cursor: 'move' };
  }
  return null;
}

export function distanceToSegmentSquared(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const lengthSquared = dx * dx + dy * dy;
  if (lengthSquared === 0) return (px - ax) * (px - ax) + (py - ay) * (py - ay);
  const t = clamp(((px - ax) * dx + (py - ay) * dy) / lengthSquared, 0, 1);
  const closestX = ax + dx * t;
  const closestY = ay + dy * t;
  return (px - closestX) * (px - closestX) + (py - closestY) * (py - closestY);
}

export function pointHitsBrushEffect(
  effect: MaskEffect,
  cssX: number,
  cssY: number,
  view: MaskViewport
): boolean {
  const geom = getBrushGeometry(effect, view);
  const local = toTransformLocal(geom, cssX, cssY, view);
  const radius = geom.radiusPx + 2;
  if (geom.basePoints.length === 1) {
    return (
      Math.hypot(local.x - geom.basePoints[0].x, local.y - geom.basePoints[0].y) <=
      radius
    );
  }
  for (let index = 1; index < geom.basePoints.length; index += 1) {
    const start = geom.basePoints[index - 1];
    const end = geom.basePoints[index];
    if (
      distanceToSegmentSquared(
        local.x,
        local.y,
        start.x,
        start.y,
        end.x,
        end.y
      ) <=
      radius * radius
    ) {
      return true;
    }
  }
  return false;
}

export function pointHitsBarLine(
  effect: MaskEffect,
  cssX: number,
  cssY: number,
  view: MaskViewport
): boolean {
  const geom = getBarGeometry(effect, view);
  const local = toTransformLocal(geom, cssX, cssY, view);
  const halfWidth = Math.max(
    geom.halfWidth * geom.scaleX + 2,
    MIN_BAR_HIT_WIDTH / 2
  );
  const halfHeight = Math.max(
    geom.halfHeight * geom.scaleY + 2,
    MIN_BAR_HIT_WIDTH / 2
  );
  return (
    Math.abs(local.x * geom.scaleX) <= halfWidth &&
    Math.abs(local.y * geom.scaleY) <= halfHeight
  );
}

export function pointHitsEffect(
  effect: MaskEffect,
  cssX: number,
  cssY: number,
  view: MaskViewport
): boolean {
  if (isBrushEffect(effect)) return pointHitsBrushEffect(effect, cssX, cssY, view);
  if (effect.type === 'bar' && effect.mode === 'line') {
    return pointHitsBarLine(effect, cssX, cssY, view);
  }
  const geom = getEffectGeometry(effect, view);
  if (!geom) return false;
  const local = toTransformLocal(geom, cssX, cssY, view);
  return (
    Math.abs(local.x) <= geom.halfWidth + 2 &&
    Math.abs(local.y) <= geom.halfHeight + 2
  );
}

export function findEditableEffectAtPoint(
  effects: MaskEffect[],
  cssX: number,
  cssY: number,
  view: MaskViewport,
  toolId?: MaskToolId | null
): MaskEffect | null {
  for (let index = effects.length - 1; index >= 0; index -= 1) {
    const effect = effects[index];
    if (
      (!toolId || effect.type === toolId) &&
      isEditableEffect(effect) &&
      pointHitsEffect(effect, cssX, cssY, view)
    ) {
      return effect;
    }
  }
  return null;
}

export function renderBrushEffect(
  ctx: CanvasRenderingContext2D,
  item: Pick<MaskImageItem, 'img' | 'width' | 'height'>,
  effect: MaskEffect,
  view: MaskViewport
): void {
  if (!item.img) return;
  const geom = getBrushGeometry(effect, view);
  const corners = [
    geom.toWorld(-geom.halfWidth, -geom.halfHeight),
    geom.toWorld(geom.halfWidth, -geom.halfHeight),
    geom.toWorld(geom.halfWidth, geom.halfHeight),
    geom.toWorld(-geom.halfWidth, geom.halfHeight),
  ];
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const point of corners) {
    minX = Math.min(minX, point.x);
    minY = Math.min(minY, point.y);
    maxX = Math.max(maxX, point.x);
    maxY = Math.max(maxY, point.y);
  }
  minX -= 2;
  minY -= 2;
  maxX += 2;
  maxY += 2;

  const x = Math.max(0, Math.floor(minX));
  const y = Math.max(0, Math.floor(minY));
  const right = Math.min(view.width, Math.ceil(maxX));
  const bottom = Math.min(view.height, Math.ceil(maxY));
  const width = right - x;
  const height = bottom - y;
  if (width < 1 || height < 1) return;

  const layer = document.createElement('canvas');
  layer.width = Math.ceil(width);
  layer.height = Math.ceil(height);
  const layerCtx = layer.getContext('2d');
  if (!layerCtx) return;
  const sourceX = (x / view.width) * item.width;
  const sourceY = (y / view.height) * item.height;
  const sourceWidth = (width / view.width) * item.width;
  const sourceHeight = (height / view.height) * item.height;

  if (effect.type === 'eraser') {
    layerCtx.drawImage(
      item.img,
      sourceX,
      sourceY,
      sourceWidth,
      sourceHeight,
      0,
      0,
      width,
      height
    );
  } else if (effect.type === 'mosaic') {
    const block = Math.max(
      2,
      Math.min(view.width, view.height) *
        (0.005 + (effect.strength / 100) * 0.035)
    );
    const pixelWidth = Math.max(1, Math.round(width / block));
    const pixelHeight = Math.max(1, Math.round(height / block));
    const sampled = document.createElement('canvas');
    sampled.width = pixelWidth;
    sampled.height = pixelHeight;
    const sampledCtx = sampled.getContext('2d');
    if (!sampledCtx) return;
    sampledCtx.imageSmoothingEnabled = true;
    sampledCtx.drawImage(
      item.img,
      sourceX,
      sourceY,
      sourceWidth,
      sourceHeight,
      0,
      0,
      pixelWidth,
      pixelHeight
    );
    layerCtx.imageSmoothingEnabled = false;
    layerCtx.drawImage(sampled, 0, 0, pixelWidth, pixelHeight, 0, 0, width, height);
  } else {
    const blurRadius = Math.max(
      1,
      Math.min(view.width, view.height) *
        (0.004 + (effect.strength / 100) * 0.036)
    );
    layerCtx.filter = `blur(${blurRadius}px)`;
    layerCtx.drawImage(
      item.img,
      sourceX,
      sourceY,
      sourceWidth,
      sourceHeight,
      0,
      0,
      width,
      height
    );
    layerCtx.filter = 'none';
  }

  const mask = document.createElement('canvas');
  mask.width = Math.max(1, Math.ceil(width));
  mask.height = Math.max(1, Math.ceil(height));
  const maskCtx = mask.getContext('2d');
  if (!maskCtx) return;
  maskCtx.fillStyle = '#ffffff';
  maskCtx.strokeStyle = '#ffffff';
  maskCtx.translate(geom.center.x - x, geom.center.y - y);
  maskCtx.rotate(geom.rotation);
  maskCtx.scale(geom.scaleX, geom.scaleY);
  drawPixelBrushPath(maskCtx, geom.basePoints, geom.radiusPx);
  layerCtx.globalCompositeOperation = 'destination-in';
  layerCtx.drawImage(mask, 0, 0);
  layerCtx.globalCompositeOperation = 'source-over';

  ctx.save();
  if (effect.type === 'mosaic' || effect.type === 'blur') {
    ctx.globalAlpha = effectOpacity(effect);
  }
  ctx.drawImage(layer, view.x + x, view.y + y, width, height);
  ctx.restore();
}

export function renderBarLine(
  ctx: CanvasRenderingContext2D,
  effect: MaskEffect,
  view: MaskViewport,
  fallbackBarColor = '#000000'
): void {
  const geom = getBarGeometry(effect, view);
  if (geom.halfWidth < 0.01 || geom.halfHeight < 0.01) return;
  const corners = [
    geom.toWorld(-geom.halfWidth, -geom.halfHeight),
    geom.toWorld(geom.halfWidth, -geom.halfHeight),
    geom.toWorld(geom.halfWidth, geom.halfHeight),
    geom.toWorld(-geom.halfWidth, geom.halfHeight),
  ];
  ctx.save();
  ctx.globalAlpha = effectOpacity(effect);
  ctx.fillStyle = normalizeHexColor(effect.color, fallbackBarColor);
  ctx.beginPath();
  ctx.moveTo(view.x + corners[0].x, view.y + corners[0].y);
  for (let index = 1; index < corners.length; index += 1) {
    ctx.lineTo(view.x + corners[index].x, view.y + corners[index].y);
  }
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

export function drawBarLineHighlight(
  ctx: CanvasRenderingContext2D,
  effect: MaskEffect,
  view: MaskViewport
): void {
  const geom = getBarGeometry(effect, view);
  const corners = [
    geom.toWorld(-geom.halfWidth, -geom.halfHeight),
    geom.toWorld(geom.halfWidth, -geom.halfHeight),
    geom.toWorld(geom.halfWidth, geom.halfHeight),
    geom.toWorld(-geom.halfWidth, geom.halfHeight),
  ];
  const start = geom.toWorld(-geom.halfWidth, 0);
  const end = geom.toWorld(geom.halfWidth, 0);
  ctx.save();
  ctx.globalAlpha = 0.16;
  ctx.fillStyle = OVERLAY_ACCENT;
  ctx.beginPath();
  ctx.moveTo(view.x + corners[0].x, view.y + corners[0].y);
  for (let index = 1; index < corners.length; index += 1) {
    ctx.lineTo(view.x + corners[index].x, view.y + corners[index].y);
  }
  ctx.closePath();
  ctx.fill();
  ctx.globalAlpha = 0.9;
  ctx.strokeStyle = OVERLAY_ACCENT;
  ctx.lineWidth = 1.3;
  ctx.setLineDash([5, 3]);
  ctx.beginPath();
  ctx.moveTo(view.x + start.x, view.y + start.y);
  ctx.lineTo(view.x + end.x, view.y + end.y);
  ctx.stroke();
  ctx.restore();
}

export function drawBrushHighlight(
  ctx: CanvasRenderingContext2D,
  effect: MaskEffect,
  view: MaskViewport
): void {
  const geom = getBrushGeometry(effect, view);
  const screenCenter = { x: view.x + geom.center.x, y: view.y + geom.center.y };
  ctx.save();
  ctx.globalAlpha = 0.14;
  ctx.fillStyle = OVERLAY_ACCENT;
  ctx.strokeStyle = OVERLAY_ACCENT;
  ctx.translate(screenCenter.x, screenCenter.y);
  ctx.rotate(geom.rotation);
  ctx.scale(geom.scaleX, geom.scaleY);
  drawPixelBrushPath(ctx, geom.basePoints, geom.radiusPx);
  ctx.restore();

  const points = geom.basePoints.map((point) => {
    const world = geom.toWorld(point.x, point.y);
    return { x: view.x + world.x, y: view.y + world.y };
  });
  ctx.save();
  ctx.globalAlpha = 0.9;
  ctx.strokeStyle = OVERLAY_ACCENT;
  ctx.lineWidth = 1.3;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  if (points.length === 1) {
    ctx.arc(points[0].x, points[0].y, Math.min(10, geom.radiusPx), 0, Math.PI * 2);
  } else if (points.length > 1) {
    ctx.moveTo(points[0].x, points[0].y);
    for (let index = 1; index < points.length; index += 1) {
      ctx.lineTo(points[index].x, points[index].y);
    }
  }
  ctx.stroke();
  ctx.restore();
}

export function drawRectHighlight(
  ctx: CanvasRenderingContext2D,
  effect: MaskEffect,
  view: MaskViewport
): void {
  const frame = getTransformFrame(effect, view);
  if (!frame) return;
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(frame.corners[0].x, frame.corners[0].y);
  for (let index = 1; index < frame.corners.length; index += 1) {
    ctx.lineTo(frame.corners[index].x, frame.corners[index].y);
  }
  ctx.closePath();
  ctx.fillStyle = 'rgba(164, 189, 196, 0.1)';
  ctx.fill();
  ctx.strokeStyle = effect.color || OVERLAY_ACCENT;
  ctx.lineWidth = 1.5;
  ctx.setLineDash([5, 3]);
  ctx.stroke();
  ctx.restore();
}

export function renderEffect(
  ctx: CanvasRenderingContext2D,
  item: Pick<MaskImageItem, 'img' | 'width' | 'height'>,
  effect: MaskEffect,
  view: MaskViewport,
  fallbackBarColor = '#000000'
): void {
  if (!item.img) return;
  if (isBrushEffect(effect)) {
    renderBrushEffect(ctx, item, effect, view);
    return;
  }
  if (effect.type === 'bar' && effect.mode === 'line') {
    renderBarLine(ctx, effect, view, fallbackBarColor);
    return;
  }
  const effectX = effect.x ?? 0;
  const effectY = effect.y ?? 0;
  const effectW = effect.w ?? 0;
  const effectH = effect.h ?? 0;
  const x = view.x + effectX * view.width;
  const y = view.y + effectY * view.height;
  const width = effectW * view.width;
  const height = effectH * view.height;
  if (width < 0.5 || height < 0.5) return;

  if (effect.type === 'mosaic') {
    const unit = Math.max(1, Math.min(width, height));
    const block = Math.max(2, unit * (0.018 + (effect.strength / 100) * 0.092));
    const pixelWidth = Math.max(1, Math.round(width / block));
    const pixelHeight = Math.max(1, Math.round(height / block));
    const sourceX = effectX * item.width;
    const sourceY = effectY * item.height;
    const sourceWidth = Math.max(1, effectW * item.width);
    const sourceHeight = Math.max(1, effectH * item.height);
    const offscreen = document.createElement('canvas');
    offscreen.width = pixelWidth;
    offscreen.height = pixelHeight;
    const offscreenCtx = offscreen.getContext('2d');
    if (!offscreenCtx) return;
    offscreenCtx.imageSmoothingEnabled = true;
    offscreenCtx.drawImage(
      item.img,
      sourceX,
      sourceY,
      sourceWidth,
      sourceHeight,
      0,
      0,
      pixelWidth,
      pixelHeight
    );
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, width, height);
    ctx.clip();
    ctx.imageSmoothingEnabled = false;
    ctx.globalAlpha = effectOpacity(effect);
    ctx.drawImage(offscreen, 0, 0, pixelWidth, pixelHeight, x, y, width, height);
    ctx.restore();
    return;
  }

  if (effect.type === 'blur') {
    const radius = Math.max(
      1.2,
      Math.min(width, height) * (0.008 + (effect.strength / 100) * 0.09)
    );
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, width, height);
    ctx.clip();
    ctx.filter = `blur(${radius}px)`;
    ctx.globalAlpha = effectOpacity(effect);
    ctx.drawImage(item.img, view.x, view.y, view.width, view.height);
    ctx.restore();
    return;
  }

  if (effect.type === 'heart') {
    const geom = getRectGeometry(effect, view);
    if (geom.halfWidth < 0.25 || geom.halfHeight < 0.25) return;
    const heartW = geom.halfWidth * 2;
    const heartH = geom.halfHeight * 2;
    const sizeRatio = 0.88 + (effect.strength / 100) * 0.1;
    const heartWidth = heartW * Math.min(0.98, sizeRatio);
    const heartHeight = heartH * Math.min(0.98, sizeRatio);
    const heartX = -heartWidth / 2;
    const heartY = -heartHeight / 2;
    const lineWidth = Math.max(1.5, Math.min(heartWidth, heartHeight) * 0.012);

    ctx.save();
    ctx.translate(view.x + geom.center.x, view.y + geom.center.y);
    ctx.rotate(geom.rotation);
    ctx.scale(geom.scaleX, geom.scaleY);
    ctx.shadowColor = 'rgba(0, 0, 0, 0.22)';
    ctx.shadowBlur = Math.max(5, Math.min(heartWidth, heartHeight) * 0.08);
    ctx.shadowOffsetY = Math.max(2, Math.min(heartWidth, heartHeight) * 0.035);
    heartPath(ctx, heartX, heartY, heartWidth, heartHeight);
    const baseColor = normalizeHexColor(effect.color, TOOLS.heart.color);
    const gradient = ctx.createLinearGradient(
      heartX,
      heartY,
      heartX,
      heartY + heartHeight
    );
    gradient.addColorStop(0, mixHexColor(baseColor, '#ffffff', 0.14));
    gradient.addColorStop(0.5, baseColor);
    gradient.addColorStop(1, mixHexColor(baseColor, '#000000', 0.12));
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.shadowColor = 'transparent';
    ctx.lineWidth = lineWidth * 1.8;
    ctx.strokeStyle = 'rgba(24, 28, 29, 0.24)';
    ctx.stroke();
    ctx.lineWidth = lineWidth;
    ctx.strokeStyle = '#e9eeea';
    ctx.stroke();

    ctx.save();
    heartPath(ctx, heartX, heartY, heartWidth, heartHeight);
    ctx.clip();
    ctx.globalAlpha = 0.14;
    ctx.fillStyle = '#ffffff';
    ctx.beginPath();
    ctx.ellipse(
      heartX + heartWidth * 0.29,
      heartY + heartHeight * 0.24,
      heartWidth * 0.12,
      heartHeight * 0.07,
      -0.52,
      0,
      Math.PI * 2
    );
    ctx.fill();
    ctx.restore();
    ctx.restore();
    return;
  }

  if (effect.type === 'bar') {
    ctx.save();
    ctx.globalAlpha = effectOpacity(effect);
    ctx.fillStyle = normalizeHexColor(effect.color, fallbackBarColor);
    ctx.fillRect(x, y, width, height);
    ctx.restore();
  }
}

export function renderItemCanvas(
  item: Pick<MaskImageItem, 'img' | 'width' | 'height' | 'effects'>,
  format: MaskFormat
): HTMLCanvasElement | null {
  if (!item.img || !item.width || !item.height) return null;
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, item.width);
  canvas.height = Math.max(1, item.height);
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  if (format === 'image/jpeg') {
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
  ctx.drawImage(item.img, 0, 0, canvas.width, canvas.height);
  const view: MaskViewport = {
    x: 0,
    y: 0,
    width: canvas.width,
    height: canvas.height,
    scale: 1,
  };
  item.effects.forEach((effect) => renderEffect(ctx, item, effect, view));
  return canvas;
}

export { ensureEffectTransform };
