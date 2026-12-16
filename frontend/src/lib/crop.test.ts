import { describe, expect, it } from 'vitest';
import {
  aspectOfBox,
  bucketFit,
  CROP_ASPECT_GROUPS,
  CROP_ASPECTS,
  maxCenteredBox,
  nearestCropAspect,
  normalizeCropAspectSetting,
  projectedSize,
  refitBoxAroundCenter,
  resolveCropAspect,
} from './crop';
import type { Preset } from '../api/types';

describe('crop aspect table', () => {
  it('contains the complete screenshot list with exact ratios and Chinese labels', () => {
    const expected: Array<[string, string, number, number]> = [
      ['8:1', '宽横幅', 8, 1],
      ['4:1', '全景', 4, 1],
      ['21:9', '电影宽屏', 21, 9],
      ['2:1', '宽幅', 2, 1],
      ['16:9', '宽屏', 16, 9],
      ['3:2', '照片', 3, 2],
      ['4:3', '电视', 4, 3],
      ['5:4', '印刷', 5, 4],
      ['1:1', '头像', 1, 1],
      ['1:8', '摩天大楼', 1, 8],
      ['1:4', '高横幅', 1, 4],
      ['1:2', '竖幅', 1, 2],
      ['9:16', '故事', 9, 16],
      ['2:3', '海报', 2, 3],
      ['3:4', '纵向', 3, 4],
      ['4:5', '社交', 4, 5],
    ];
    expect(CROP_ASPECTS.map((entry) => [entry.id, entry.name, entry.width, entry.height])).toEqual(expected);
    expect(new Set(CROP_ASPECTS.map((entry) => entry.id)).size).toBe(16);
    expect(CROP_ASPECTS.filter((entry) => entry.id === '1:1')).toHaveLength(1);
    expect(CROP_ASPECT_GROUPS.map((group) => group.label)).toEqual(['横幅', '竖幅']);
    expect(CROP_ASPECT_GROUPS[0].entries).toHaveLength(9);
    expect(CROP_ASPECT_GROUPS[1].entries).toHaveLength(7);
    for (const entry of CROP_ASPECTS) {
      expect(entry.ratio).toBe(entry.width / entry.height);
      expect(entry.label).toContain(entry.name);
    }
  });
});

describe('automatic crop aspect matching', () => {
  it.each([
    [1600, 900, '16:9'],
    [1280, 960, '4:3'],
    [1024, 1024, '1:1'],
    [1080, 1920, '9:16'],
    [8000, 1000, '8:1'],
    [1000, 8000, '1:8'],
    [2000, 1000, '2:1'],
    [1000, 2000, '1:2'],
    [1800, 1000, '16:9'],
    [1920, 1080, '16:9'],
  ])('matches %ix%i to %s', (width, height, expected) => {
    expect(nearestCropAspect(width, height)?.id).toBe(expected);
  });

  it('uses a deterministic wider-ratio tie-break at equal log distance', () => {
    const sourceRatio = 1372105 / 2587266;
    const wideDistance = Math.abs(Math.log(sourceRatio / (9 / 16)));
    const narrowDistance = Math.abs(Math.log(sourceRatio / (1 / 2)));
    expect(wideDistance).toBeCloseTo(narrowDistance, 12);
    expect(nearestCropAspect(1372105, 2587266)?.id).toBe('9:16');
  });

  it('matches newly supported ratios instead of the old neighbors', () => {
    expect(nearestCropAspect(300, 800)?.id).toBe('1:2');
  });

  it('returns null for invalid dimensions', () => {
    expect(nearestCropAspect(0, 900)).toBeNull();
    expect(nearestCropAspect(1600, -1)).toBeNull();
  });
});

describe('automatic crop boxes and persisted settings', () => {
  it('builds the largest centered crop without upscaling or overflowing', () => {
    const resolved = resolveCropAspect('auto', 1800, 1000);
    expect(resolved.mode).toBe('auto');
    expect(resolved.entry?.id).toBe('16:9');
    expect(resolved.box.y).toBe(0);
    expect(resolved.box.h).toBe(1);
    expect(resolved.box.x).toBeGreaterThan(0);
    expect(resolved.box.x + resolved.box.w).toBeLessThan(1);
    expect(resolved.box.x).toBeCloseTo((1 - resolved.box.w) / 2);
    expect(aspectOfBox(resolved.box, 1800, 1000)).toBeCloseTo(16 / 9);
    const [width, height] = projectedSize(resolved.box, 1800, 1000);
    expect(width).toBeLessThanOrEqual(1800);
    expect(height).toBeLessThanOrEqual(1000);
    expect(width / height).toBeCloseTo(16 / 9, 2);
  });

  it('keeps the full image when the source already matches', () => {
    for (const [width, height, id] of [
      [1600, 900, '16:9'], [2000, 1000, '2:1'], [1080, 1920, '9:16'],
      [1000, 2000, '1:2'], [8000, 1000, '8:1'],
    ] as const) {
      const resolved = resolveCropAspect('auto', width, height);
      expect(resolved.entry?.id).toBe(id);
      expect(resolved.box).toEqual({ x: 0, y: 0, w: 1, h: 1 });
      expect(projectedSize(resolved.box, width, height)).toEqual([width, height]);
    }
  });

  it('supports explicit ratios and free crop', () => {
    const fixed = resolveCropAspect('21:9', 2100, 1200);
    expect(fixed.mode).toBe('fixed');
    expect(fixed.box.h).toBeCloseTo(0.75);
    expect(projectedSize(fixed.box, 2100, 1200)).toEqual([2100, 900]);
    expect(aspectOfBox(fixed.box, 2100, 1200)).toBeCloseTo(21 / 9);
    const wide = resolveCropAspect('2:1', 1600, 900);
    expect(wide.mode).toBe('fixed');
    expect(wide.entry?.id).toBe('2:1');
    expect(projectedSize(wide.box, 1600, 900)).toEqual([1600, 800]);
    expect(aspectOfBox(wide.box, 1600, 900)).toBeCloseTo(2);
    expect(wide.box.x).toBe(0);
    expect(wide.box.y + wide.box.h / 2).toBeCloseTo(0.5);
    const tall = resolveCropAspect('1:2', 900, 1600);
    expect(tall.mode).toBe('fixed');
    expect(tall.entry?.id).toBe('1:2');
    expect(projectedSize(tall.box, 900, 1600)).toEqual([800, 1600]);
    expect(aspectOfBox(tall.box, 900, 1600)).toBeCloseTo(1 / 2);
    expect(tall.box.y).toBe(0);
    expect(tall.box.x + tall.box.w / 2).toBeCloseTo(0.5);
    const free = resolveCropAspect('free', 2000, 1000);
    expect(free).toMatchObject({ mode: 'free', aspect: null, box: { x: 0, y: 0, w: 1, h: 1 } });
  });

  it('migrates legacy persisted numeric choices and treats old default 1 as auto', () => {
    expect(normalizeCropAspectSetting(1)).toBe('auto');
    expect(normalizeCropAspectSetting('1')).toBe('auto');
    expect(normalizeCropAspectSetting(0)).toBe('free');
    expect(normalizeCropAspectSetting(0.8)).toBe('4:5');
    expect(normalizeCropAspectSetting(1.333333)).toBe('4:3');
    expect(normalizeCropAspectSetting(1.777778)).toBe('16:9');
    expect(normalizeCropAspectSetting(2)).toBe('2:1');
    expect(normalizeCropAspectSetting('2:1')).toBe('2:1');
    expect(normalizeCropAspectSetting('1:2')).toBe('1:2');
    expect(normalizeCropAspectSetting('16:9')).toBe('16:9');
    expect(normalizeCropAspectSetting(null)).toBe('auto');
  });
});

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

  it('refits around the current center while keeping the locked ratio', () => {
    const box = { x: 0.1, y: 0.1, w: 0.5, h: 0.2 };
    const refit = refitBoxAroundCenter(box, 1600, 900, 16 / 9);
    expect(refit.x + refit.w / 2).toBeCloseTo(box.x + box.w / 2);
    expect(refit.y + refit.h / 2).toBeCloseTo(box.y + box.h / 2);
    expect(aspectOfBox(refit, 1600, 900)).toBeCloseTo(16 / 9);
    expect(refit.w).toBeLessThanOrEqual(box.w);
    expect(refit.h).toBeLessThanOrEqual(box.h);
  });
});
