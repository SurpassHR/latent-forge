import { describe, expect, it } from 'vitest';
import { selectionBetween, useStudioStore } from './studio';

describe('selectionBetween', () => {
  it('includes both ends of a forward range', () => {
    expect(selectionBetween(['a', 'b', 'c', 'd'], 1, 2)).toEqual(['b', 'c']);
  });

  it('normalizes a backward range', () => {
    expect(selectionBetween(['a', 'b', 'c', 'd'], 3, 1)).toEqual(['b', 'c', 'd']);
  });
});

describe('theme', () => {
  it('toggles between dark and light', () => {
    useStudioStore.setState({ theme: 'dark' });
    useStudioStore.getState().toggleTheme();
    expect(useStudioStore.getState().theme).toBe('light');
    useStudioStore.getState().toggleTheme();
    expect(useStudioStore.getState().theme).toBe('dark');
  });
});
