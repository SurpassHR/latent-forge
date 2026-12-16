import { beforeEach, describe, expect, it } from 'vitest';
import { migrateLegacyUiState } from './legacyUiMigration';

describe('legacy UI preference migration', () => {
  beforeEach(() => localStorage.clear());

  it('moves theme, density, inspector and crop state out of the old store key', () => {
    localStorage.setItem('lora-studio-ui', JSON.stringify({
      state: {
        theme: 'light',
        density: 'compact',
        inspectorOpen: false,
        inspectorPinned: true,
        cropAspect: 0.8,
      },
      version: 0,
    }));

    const migrated = migrateLegacyUiState();
    expect(migrated).toEqual({ theme: 'light', density: 'compact', cropAspect: '4:5' });
    expect(JSON.parse(localStorage.getItem('lora-studio-inspector') ?? '{}')).toEqual({ open: false, pinned: true });
    expect(JSON.parse(localStorage.getItem('lora-studio-workspace') ?? '{}')).toEqual({
      state: { cropAspect: '4:5' },
      version: 1,
    });
  });

  it('turns the legacy default cropAspect=1 into automatic matching', () => {
    localStorage.setItem('lora-studio-ui', JSON.stringify({
      state: { cropAspect: 1 },
      version: 0,
    }));

    expect(migrateLegacyUiState().cropAspect).toBe('auto');
    expect(JSON.parse(localStorage.getItem('lora-studio-workspace') ?? '{}')).toEqual({
      state: { cropAspect: 'auto' },
      version: 1,
    });
  });

  it('does not overwrite already migrated state', () => {
    localStorage.setItem('lora-studio-ui', JSON.stringify({ state: { inspectorOpen: false, cropAspect: 0.8 } }));
    localStorage.setItem('lora-studio-inspector', JSON.stringify({ open: true, pinned: false }));
    localStorage.setItem('lora-studio-workspace', JSON.stringify({ state: { cropAspect: 1 }, version: 0 }));

    const migrated = migrateLegacyUiState();
    expect(migrated.cropAspect).toBeUndefined();
    expect(JSON.parse(localStorage.getItem('lora-studio-inspector') ?? '{}')).toEqual({ open: true, pinned: false });
  });
});
