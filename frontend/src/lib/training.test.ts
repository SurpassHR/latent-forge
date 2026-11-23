import { describe, expect, it } from 'vitest';
import { trainingFamilyOptions } from './training';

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
