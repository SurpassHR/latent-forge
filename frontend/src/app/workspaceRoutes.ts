import type { WorkspaceStage } from '../api/types';

export const FOCUS_AGENT_INPUT_EVENT = 'studio:focus-agent-input';

/** One mapping for the shell nav, so adding a workspace page does not mean
 * editing every page's onNavigate switch. */
export function workspaceStagePath(stage: WorkspaceStage, projectName?: string): string {
  if (stage === 'library') return '/library';
  if (stage === 'collect') return '/collect';
  if (stage === 'queue') return '/train';
  if (stage === 'agent') return '/agent';
  if (stage === 'workflows') return '/workflows';
  if (stage === 'runtimes') return '/runtimes';
  if (stage === 'settings') return '/library';
  if (!projectName) return '/library';
  return `/project/${encodeURIComponent(projectName)}/${stage}`;
}

/** Whether a router pathname belongs to the persistent Agent conversation page. */
export function isAgentPagePath(pathname: string): boolean {
  const parts = pathname.split('/').filter(Boolean);
  const offset = parts[0] === 'preview' ? 1 : 0;
  return parts[offset] === 'agent';
}

/** Extract the session id from `/agent/<id>` or `/preview/agent/<id>`. */
export function agentSessionIdFromPath(pathname: string, preview = false): string | null {
  const parts = pathname.split('/').filter(Boolean);
  const offset = preview && parts[0] === 'preview' ? 1 : 0;
  if (parts[offset] !== 'agent') return null;
  return parts[offset + 1] ? decodeURIComponent(parts[offset + 1]) : null;
}

