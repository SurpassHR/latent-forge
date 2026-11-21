import type { Preset } from '../api/types';

export interface CropBox {
  x: number;
  y: number;
  w: number;
  h: number;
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
