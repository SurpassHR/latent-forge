export type WorkspaceSettingsTab =
  | 'workspace' | 'fizgig' | 'modal' | 'upscale' | 'caption' | 'agent' | 'providers';

export function normalizeWorkspaceSettingsTab(tab: string | undefined): WorkspaceSettingsTab {
  if (tab === 'backend') return 'fizgig';
  if (tab === 'fizgig' || tab === 'modal' || tab === 'upscale' || tab === 'caption'
      || tab === 'agent' || tab === 'providers') {
    return tab;
  }
  return 'workspace';
}

export function openWorkspaceSettings(tab: WorkspaceSettingsTab = 'workspace') {
  window.dispatchEvent(new CustomEvent('studio:open-workspace-settings', { detail: { tab } }));
}
