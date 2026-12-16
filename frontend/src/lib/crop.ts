import type { Preset } from '../api/types';

export interface CropBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export type CropAspectId =
  | '8:1'
  | '4:1'
  | '21:9'
  | '2:1'
  | '16:9'
  | '3:2'
  | '4:3'
  | '5:4'
  | '1:1'
  | '1:8'
  | '1:4'
  | '1:2'
  | '9:16'
  | '2:3'
  | '3:4'
  | '4:5';

export interface CropAspectEntry {
  id: CropAspectId;
  label: string;
  name: string;
  width: number;
  height: number;
  ratio: number;
  group: '横幅' | '竖幅';
}

/** Complete crop-ratio table, in shared UI order. Ratios are exact width/height values. */
export const CROP_ASPECTS: readonly CropAspectEntry[] = [
  { id: '8:1', label: '8:1 宽横幅', name: '宽横幅', width: 8, height: 1, ratio: 8 / 1, group: '横幅' },
  { id: '4:1', label: '4:1 全景', name: '全景', width: 4, height: 1, ratio: 4 / 1, group: '横幅' },
  { id: '21:9', label: '21:9 电影宽屏', name: '电影宽屏', width: 21, height: 9, ratio: 21 / 9, group: '横幅' },
  { id: '2:1', label: '2:1 宽幅', name: '宽幅', width: 2, height: 1, ratio: 2 / 1, group: '横幅' },
  { id: '16:9', label: '16:9 宽屏', name: '宽屏', width: 16, height: 9, ratio: 16 / 9, group: '横幅' },
  { id: '3:2', label: '3:2 照片', name: '照片', width: 3, height: 2, ratio: 3 / 2, group: '横幅' },
  { id: '4:3', label: '4:3 电视', name: '电视', width: 4, height: 3, ratio: 4 / 3, group: '横幅' },
  { id: '5:4', label: '5:4 印刷', name: '印刷', width: 5, height: 4, ratio: 5 / 4, group: '横幅' },
  { id: '1:1', label: '1:1 头像', name: '头像', width: 1, height: 1, ratio: 1 / 1, group: '横幅' },
  { id: '1:8', label: '1:8 摩天大楼', name: '摩天大楼', width: 1, height: 8, ratio: 1 / 8, group: '竖幅' },
  { id: '1:4', label: '1:4 高横幅', name: '高横幅', width: 1, height: 4, ratio: 1 / 4, group: '竖幅' },
  { id: '1:2', label: '1:2 竖幅', name: '竖幅', width: 1, height: 2, ratio: 1 / 2, group: '竖幅' },
  { id: '9:16', label: '9:16 故事', name: '故事', width: 9, height: 16, ratio: 9 / 16, group: '竖幅' },
  { id: '2:3', label: '2:3 海报', name: '海报', width: 2, height: 3, ratio: 2 / 3, group: '竖幅' },
  { id: '3:4', label: '3:4 纵向', name: '纵向', width: 3, height: 4, ratio: 3 / 4, group: '竖幅' },
  { id: '4:5', label: '4:5 社交', name: '社交', width: 4, height: 5, ratio: 4 / 5, group: '竖幅' },
];

export const CROP_ASPECT_BY_ID = new Map<CropAspectId, CropAspectEntry>(
  CROP_ASPECTS.map((entry) => [entry.id, entry]),
);

export const CROP_ASPECT_GROUPS: ReadonlyArray<{ label: '横幅' | '竖幅'; entries: readonly CropAspectEntry[] }> = [
  { label: '横幅', entries: CROP_ASPECTS.filter((entry) => entry.group === '横幅') },
  { label: '竖幅', entries: CROP_ASPECTS.filter((entry) => entry.group === '竖幅') },
];

export type CropAspectSetting = 'auto' | 'free' | CropAspectId;

export const DEFAULT_CROP_ASPECT: CropAspectSetting = 'auto';

const TIE_EPSILON = 1e-12;

function nearestCropAspectForRatio(ratio: number): CropAspectEntry | null {
  if (!Number.isFinite(ratio) || ratio <= 0) return null;
  let best: CropAspectEntry | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const entry of CROP_ASPECTS) {
    const distance = Math.abs(Math.log(ratio / entry.ratio));
    const tied = Math.abs(distance - bestDistance) <= TIE_EPSILON;
    // Equal log-distance ties deterministically prefer the wider ratio.
    if (!best || distance < bestDistance - TIE_EPSILON
      || (tied && entry.ratio > best.ratio)) {
      best = entry;
      bestDistance = distance;
    }
  }
  return best;
}

/** Match a pixel size to the nearest table ratio by |ln(source ratio / target ratio)|. */
export function nearestCropAspect(width: number, height: number): CropAspectEntry | null {
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) return null;
  return nearestCropAspectForRatio(width / height);
}

function normalizeLegacyNumericAspect(value: number): CropAspectSetting {
  if (value === 0) return 'free';
  if (!Number.isFinite(value) || value <= 0) return DEFAULT_CROP_ASPECT;
  // The old persisted store always wrote its default 1:1 as 1, even when the
  // user never chose a fixed ratio. Treat it as the new automatic default.
  if (Math.abs(value - 1) < 1e-6) return DEFAULT_CROP_ASPECT;
  return nearestCropAspectForRatio(value)?.id ?? DEFAULT_CROP_ASPECT;
}

/** Normalize current and legacy persisted cropAspect values into one canonical type. */
export function normalizeCropAspectSetting(value: unknown): CropAspectSetting {
  if (value === 'auto' || value === 'free') return value;
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (trimmed === 'auto' || trimmed === 'free') return trimmed;
    if (CROP_ASPECT_BY_ID.has(trimmed as CropAspectId)) return trimmed as CropAspectId;
    if (!trimmed) return DEFAULT_CROP_ASPECT;
    const numeric = Number(trimmed);
    return Number.isFinite(numeric) ? normalizeLegacyNumericAspect(numeric) : DEFAULT_CROP_ASPECT;
  }
  if (typeof value === 'number') return normalizeLegacyNumericAspect(value);
  return DEFAULT_CROP_ASPECT;
}

export interface ResolvedCropAspect {
  setting: CropAspectSetting;
  mode: 'auto' | 'fixed' | 'free';
  entry: CropAspectEntry | null;
  aspect: number | null;
  box: CropBox;
}

/** Resolve the dropdown choice plus source dimensions into a ratio and initial box. */
export function resolveCropAspect(value: unknown, width: number, height: number): ResolvedCropAspect {
  const setting = normalizeCropAspectSetting(value);
  if (setting === 'free') {
    return { setting, mode: 'free', entry: null, aspect: null, box: { x: 0, y: 0, w: 1, h: 1 } };
  }
  if (setting === 'auto') {
    const entry = nearestCropAspect(width, height);
    return {
      setting,
      mode: 'auto',
      entry,
      aspect: entry?.ratio ?? null,
      box: entry ? maxCenteredBox(width, height, entry.ratio) : { x: 0, y: 0, w: 1, h: 1 },
    };
  }
  const entry = CROP_ASPECT_BY_ID.get(setting) ?? null;
  return {
    setting,
    mode: entry ? 'fixed' : 'free',
    entry,
    aspect: entry?.ratio ?? null,
    box: entry ? maxCenteredBox(width, height, entry.ratio) : { x: 0, y: 0, w: 1, h: 1 },
  };
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function aspectOfBox(box: Pick<CropBox, 'w' | 'h'>, width: number, height: number): number {
  return (box.w * width) / Math.max(1, box.h * height);
}

export function maxCenteredBox(naturalWidth: number, naturalHeight: number, aspect: number): CropBox {
  if (!naturalWidth || !naturalHeight || !aspect) return { x: 0, y: 0, w: 1, h: 1 };
  const fractionAspect = (aspect * naturalHeight) / naturalWidth;
  let w = 1;
  let h = 1;
  if (fractionAspect < 1) w = fractionAspect;
  else h = 1 / fractionAspect;
  return { x: (1 - w) / 2, y: (1 - h) / 2, w, h };
}

export function clampBox(box: CropBox): CropBox {
  const w = clamp(box.w, 0.01, 1);
  const h = clamp(box.h, 0.01, 1);
  return {
    w,
    h,
    x: clamp(box.x, 0, 1 - w),
    y: clamp(box.y, 0, 1 - h),
  };
}

export function projectedSize(box: Pick<CropBox, 'w' | 'h'>, width: number, height: number): [number, number] {
  return [Math.max(1, Math.round(box.w * width)), Math.max(1, Math.round(box.h * height))];
}

export function refitBoxAroundCenter(box: CropBox, naturalWidth: number, naturalHeight: number, aspect: number): CropBox {
  const centerX = box.x + box.w / 2;
  const centerY = box.y + box.h / 2;
  const fractionAspect = (aspect * naturalHeight) / naturalWidth;
  let w = box.w;
  let h = w / fractionAspect;
  if (h > box.h) {
    h = box.h;
    w = h * fractionAspect;
  }
  return clampBox({ x: centerX - w / 2, y: centerY - h / 2, w, h });
}

export function bucketFit(width: number, height: number, preset: Preset) {
  const area = preset.resolution * preset.resolution;
  const scale = Math.sqrt(area / Math.max(1, width * height));
  const snap = (value: number) => Math.max(
    preset.bucket_steps,
    Math.round(value / preset.bucket_steps) * preset.bucket_steps,
  );
  const bucketWidth = Math.min(Math.max(snap(width * scale), preset.bucket_min), preset.bucket_max);
  const bucketHeight = Math.min(Math.max(snap(height * scale), preset.bucket_min), preset.bucket_max);
  const cover = Math.max(bucketWidth / width, bucketHeight / height);
  const crop = 1 - (bucketWidth * bucketHeight) / ((width * cover) * (height * cover));
  return {
    width: bucketWidth,
    height: bucketHeight,
    crop: Math.max(0, crop),
    upscaled: cover > 1,
  };
}

export function moveBox(box: CropBox, dx: number, dy: number): CropBox {
  return clampBox({ ...box, x: box.x + dx, y: box.y + dy });
}

export function resizeBox(
  handle: 'nw' | 'ne' | 'sw' | 'se',
  start: CropBox,
  dx: number,
  dy: number,
  aspect: number | null,
  naturalWidth: number,
  naturalHeight: number,
): CropBox {
  const min = 0.02;
  let left = start.x;
  let top = start.y;
  let right = start.x + start.w;
  let bottom = start.y + start.h;
  if (handle.includes('w')) left = clamp(start.x + dx, 0, right - min);
  if (handle.includes('e')) right = clamp(start.x + start.w + dx, left + min, 1);
  if (handle.includes('n')) top = clamp(start.y + dy, 0, bottom - min);
  if (handle.includes('s')) bottom = clamp(start.y + start.h + dy, top + min, 1);
  let w = right - left;
  let h = bottom - top;
  if (aspect) {
    const fractionAspect = (aspect * naturalHeight) / naturalWidth;
    if (w / h > fractionAspect) w = h * fractionAspect;
    else h = w / fractionAspect;
    if (handle.includes('w')) left = right - w;
    if (handle.includes('n')) top = bottom - h;
  }
  return clampBox({ x: left, y: top, w, h });
}
