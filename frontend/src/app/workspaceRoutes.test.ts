import { describe, expect, it } from 'vitest';
import { agentSessionIdFromPath, isAgentPagePath } from './workspaceRoutes';

describe('agent routes', () => {
  it('recognizes the Agent page and extracts its session id', () => {
    expect(isAgentPagePath('/agent')).toBe(true);
    expect(isAgentPagePath('/agent/abc123')).toBe(true);
    expect(isAgentPagePath('/preview/agent')).toBe(true);
    expect(isAgentPagePath('/preview/agent/abc123')).toBe(true);
    expect(agentSessionIdFromPath('/agent/abc123')).toBe('abc123');
    expect(agentSessionIdFromPath('/preview/agent/abc123', true)).toBe('abc123');
    expect(agentSessionIdFromPath('/agent')).toBeNull();
  });

  it('does not mistake a project named agent for the Agent page', () => {
    expect(isAgentPagePath('/project/agent/curate')).toBe(false);
    expect(isAgentPagePath('/preview/project/agent/curate')).toBe(false);
  });
});
