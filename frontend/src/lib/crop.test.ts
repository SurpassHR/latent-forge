import { describe, expect, it } from 'vitest';
import { aspectOfBox, bucketFit, maxCenteredBox, projectedSize } from './crop';
import type { Preset } from '../api/types';

describe('crop geometry', () => {
  it('fits a square crop inside a landscape image without distortion', () => {
    const box = maxCenteredBox(1600, 900, 1);
    expect(box.h).toBeCloseTo(1);
    expect(box.w).toBeCloseTo(900 / 1600);
    expect(box.x).toBeCloseTo((1 - box.w) / 2);
    expect(aspectOfBox(box, 1600, 900)).toBeCloseTo(1);
  });

  it('projects a fractional crop to source pixels', () => {
    expect(projectedSize({ w: 0.5, h: 0.25 }, 800, 600)).toEqual([400, 150]);
  });

  it('matches the training bucket estimator', () => {
    const preset: Preset = {
      id: 'sdxl', label: 'SDXL', resolution: 1024, bucket_min: 512,
      bucket_max: 1536, bucket_steps: 64, upscale_short_edge: 1280, note: '',
    };
    expect(bucketFit(1024, 1024, preset)).toMatchObject({ width: 1024, height: 1024, crop: 0, upscaled: false });
    const tall = bucketFit(512, 1536, preset);
    expect(tall.width).toBeGreaterThanOrEqual(512);
    expect(tall.height).toBeLessThanOrEqual(1536);
    expect(tall.upscaled).toBe(true);
  });
});
