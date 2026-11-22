import { describe, expect, it } from 'vitest';
import { formatResolution } from './image';

describe('formatResolution', () => {
  it('renders width and height in pixels', () => {
    expect(formatResolution([1200, 1500])).toBe('1200 × 1500 px');
  });

  it('falls back when the image has not loaded', () => {
    expect(formatResolution(null)).toBe('分辨率未知');
  });
});
