import { describe, expect, it } from 'vitest';
import { normalizeWorkspaceSettingsTab } from './workspaceSettings';

describe('workspace settings tabs', () => {
  it('maps the old training-backend tab to Fizgig', () => {
    expect(normalizeWorkspaceSettingsTab('backend')).toBe('fizgig');
  });

  it('keeps the split backend panels', () => {
    expect(normalizeWorkspaceSettingsTab('modal')).toBe('modal');
    expect(normalizeWorkspaceSettingsTab('upscale')).toBe('upscale');
    expect(normalizeWorkspaceSettingsTab('caption')).toBe('caption');
  });

  it('falls back to the workspace overview', () => {
    expect(normalizeWorkspaceSettingsTab(undefined)).toBe('workspace');
    expect(normalizeWorkspaceSettingsTab('nope')).toBe('workspace');
  });
});
