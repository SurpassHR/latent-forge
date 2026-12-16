import { beforeEach, describe, expect, it, vi } from 'vitest';
import { selectionBetween } from './studio';

describe('selectionBetween', () => {
  it('includes both ends of a forward range', () => {
    expect(selectionBetween(['a', 'b', 'c', 'd'], 1, 2)).toEqual(['b', 'c']);
  });

  it('normalizes a backward range', () => {
    expect(selectionBetween(['a', 'b', 'c', 'd'], 3, 1)).toEqual(['b', 'c', 'd']);
  });
});

describe('studio workspace crop aspect persistence', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.resetModules();
  });

  it('defaults to automatic matching and migrates old persisted cropAspect=1', async () => {
    localStorage.setItem('lora-studio-workspace', JSON.stringify({
      state: { cropAspect: 1 },
      version: 0,
    }));
    const { useStudioStore } = await import('./studio');
    expect(useStudioStore.getState().cropAspect).toBe('auto');
  });

  it('keeps canonical ratios and migrates legacy numeric choices', async () => {
    localStorage.setItem('lora-studio-workspace', JSON.stringify({
      state: { cropAspect: 0.8 },
      version: 0,
    }));
    const { useStudioStore } = await import('./studio');
    expect(useStudioStore.getState().cropAspect).toBe('4:5');
  });
});
