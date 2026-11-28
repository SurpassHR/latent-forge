export type WorkspaceSettingsTab = 'workspace' | 'backend' | 'providers';

export function openWorkspaceSettings(tab: WorkspaceSettingsTab = 'workspace') {
  window.dispatchEvent(new CustomEvent('studio:open-workspace-settings', { detail: { tab } }));
}
