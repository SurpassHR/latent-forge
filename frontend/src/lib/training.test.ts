import { describe, expect, it } from 'vitest';
import { TRAIN_MEGAPIXELS, megapixelLabel, trainSide, trainingFamilyOptions } from './training';

describe('trainSide', () => {
  it('matches the trainer square area on the 16-pixel grid', () => {
    expect(trainSide('1.0')).toBe(992);
    expect(trainSide('1.05')).toBe(1024);
    expect(trainSide('2.4')).toBe(1536);
    expect(trainSide('4.2')).toBe(2048);
  });

  it('labels the megapixel choice with its pixel size', () => {
    expect(megapixelLabel('2.4')).toBe('2.4 MP · 1536×1536');
  });

  it('offers every choice the trainer accepts, 1536 included', () => {
    expect(TRAIN_MEGAPIXELS).toContain('2.4');
    expect(TRAIN_MEGAPIXELS.map((mp) => trainSide(mp))).toContain(1536);
  });
});

describe('trainingFamilyOptions', () => {
  it('keeps the dropdown explainable before Fizgig loads its schema', () => {
    expect(trainingFamilyOptions([], 'krea2')).toEqual([{
      value: 'krea2',
      label: 'Krea 2 · 默认（Fizgig 就绪后加载完整列表）',
      pendingSchema: true,
    }]);
  });

  it('uses the live schema once available', () => {
    expect(trainingFamilyOptions([
      { key: 'moss_image', display_name: 'MOSS-Image' },
      { key: 'minimax', gui_label: 'MiniMax H3' },
    ], 'krea2')).toEqual([
      { value: 'moss_image', label: 'MOSS-Image', pendingSchema: false },
      { value: 'minimax', label: 'MiniMax H3', pendingSchema: false },
    ]);
  });
});
