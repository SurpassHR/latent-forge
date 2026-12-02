import { describe, expect, it } from 'vitest';
import { datasetNameError, uniqueDatasetName } from './names';

const takenBy = (...names: string[]) => (name: string) => names.includes(name);

describe('datasetNameError', () => {
  it('accepts a free, legal name', () => {
    expect(datasetNameError('merged_20260101', takenBy('example_dataset'))).toBeNull();
  });

  it('flags a name that already exists', () => {
    expect(datasetNameError('example_dataset', takenBy('example_dataset')))
      .toBe('已有同名数据集「example_dataset」，换一个名字');
  });

  it('flags characters the server rejects', () => {
    expect(datasetNameError('a b', takenBy())).toMatch(/只能用/);
  });

  it('stays quiet while the field is empty', () => {
    expect(datasetNameError('   ', takenBy('x'))).toBeNull();
  });
});

describe('uniqueDatasetName', () => {
  it('keeps the base name when free', () => {
    expect(uniqueDatasetName('merged_1', takenBy())).toBe('merged_1');
  });

  it('suffixes collisions', () => {
    expect(uniqueDatasetName('merged_1', takenBy('merged_1', 'merged_1_2'))).toBe('merged_1_3');
  });
});
