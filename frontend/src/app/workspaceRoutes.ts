import type { WorkspaceStage } from '../api/types';

/** One mapping for the shell nav, so adding a workspace page does not mean
 * editing every page's onNavigate switch. */
export function workspaceStagePath(stage: WorkspaceStage, projectName?: string): string {
  if (stage === 'library') return '/library';
  if (stage === 'collect') return '/collect';
  if (stage === 'queue') return '/train';
  if (stage === 'workflows') return '/workflows';
  if (stage === 'runtimes') return '/runtimes';
  if (stage === 'settings') return '/library';
  if (!projectName) return '/library';
  return `/project/${encodeURIComponent(projectName)}/${stage}`;
}

