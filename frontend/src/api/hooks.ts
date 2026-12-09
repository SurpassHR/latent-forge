import { useEffect, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import type { JobEvent } from './types';
import type { AgentStreamEvent } from './types';

export function useDatasets() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.datasets,
    queryFn: () => source.listDatasets(),
    refetchInterval: 8_000,
  });
}

export function useDataset(name: string | undefined) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.dataset(name || ''),
    queryFn: () => source.getDataset(name as string),
    enabled: Boolean(name),
  });
}

export function useJobs() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.jobs,
    queryFn: () => source.listJobs(),
    refetchInterval: 5_000,
  });
}

export function usePresets() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.presets,
    queryFn: () => source.getPresets(),
    staleTime: 60_000,
  });
}

export function useSchemes() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.schemes,
    queryFn: () => source.getSchemes(),
    staleTime: 60_000,
  });
}

export function useSettings() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.settings,
    queryFn: () => source.getSettings(),
    staleTime: 30_000,
  });
}

export function useServerStatus() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.server,
    queryFn: () => source.getServerStatus(),
    refetchInterval: 20_000,
    retry: 0,
  });
}

/** Who is answering on :8000 — pid, uptime, and whether its code is stale. */
export function useServerInfo() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.version,
    queryFn: () => source.getVersion(),
    refetchInterval: 30_000,
    retry: 0,
  });
}

export function useVersion() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.version,
    queryFn: () => source.getVersion(),
    staleTime: 60_000,
  });
}

export function useFizgig() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.fizgig,
    queryFn: () => source.getFizgig(),
    retry: 0,
  });
}

export function useFizgigProcess() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.fizgigProcess,
    queryFn: () => source.getFizgigProcess(),
    refetchInterval: (query) => {
      const phase = query.state.data?.phase;
      return phase && ['starting', 'stopping'].includes(phase) ? 1_500 : 6_000;
    },
    retry: 0,
  });
}

export function useCaptionBackend() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.captionBackend,
    queryFn: () => source.getCaptionBackend(),
    refetchInterval: 6_000,
    retry: 0,
  });
}

export function useTrainingQueue() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.trainingQueue,
    queryFn: () => source.getTrainingQueue(),
    refetchInterval: 3_000,
    retry: 0,
  });
}

export function useModalRuntime() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.modalRuntime,
    queryFn: () => source.getModalRuntime(),
    refetchInterval: (query) => {
      const phase = query.state.data?.phase;
      return phase && ['preparing', 'deploying', 'starting_fizgig', 'stopping'].includes(phase)
        ? 2_000
        : 8_000;
    },
    retry: 0,
  });
}

export function useWorkflows() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.workflows,
    queryFn: () => source.listWorkflows(),
    refetchInterval: 4_000,
    retry: 0,
  });
}

export function useWorkflow(workflowId: string | undefined) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.workflow(workflowId || ''),
    queryFn: () => source.getWorkflow(workflowId as string),
    enabled: Boolean(workflowId),
    refetchInterval: 2_000,
    retry: 0,
  });
}

export function useJobStream(jobId: string | null | undefined, onEvent: (event: JobEvent) => void) {
  const source = useStudioSource();
  const handler = useRef(onEvent);
  handler.current = onEvent;
  useEffect(() => {
    if (!jobId) return;
    return source.openJobStream(jobId, {
      onEvent: (event) => handler.current(event),
    }).close;
  }, [jobId, source]);
}

export function useAgentStatus(enabled = true) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentStatus,
    queryFn: () => source.getAgentStatus(),
    enabled,
    staleTime: 10_000,
    retry: 0,
  });
}

export function useAgentModels(enabled = true) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentModels,
    queryFn: () => source.listAgentModels(),
    enabled,
    staleTime: 30_000,
    retry: 0,
  });
}

export function useAgentAuth(enabled = true) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentAuth,
    queryFn: () => source.getAgentAuth(),
    enabled,
    staleTime: 10_000,
    retry: 0,
  });
}

export function useAgentMcp(enabled = true) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentMcp,
    queryFn: () => source.listAgentMcp(),
    enabled,
    staleTime: 60_000,
    retry: 0,
  });
}

export function useModelSettings(providerId = '', enabled = true, refetchInterval = 0) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.modelSettings(providerId),
    queryFn: () => source.getModelSettings(providerId),
    enabled,
    staleTime: 20_000,
    refetchInterval: refetchInterval || false,
    retry: 0,
  });
}

export function useAgentSessions(limit = 20, enabled = true) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentSessions,
    queryFn: () => source.listAgentSessions(limit),
    enabled,
    staleTime: 2_000,
    retry: 0,
  });
}

export function useAgentSession(sessionId: string | null) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentSession(sessionId || ''),
    queryFn: () => source.getAgentSession(sessionId as string),
    enabled: Boolean(sessionId),
    refetchInterval: (query) => query.state.data?.status === 'running' ? 2_500 : false,
  });
}

export function useAgentStream(sessionId: string | null, onError?: (message: string) => void) {
  const source = useStudioSource();
  const client = useQueryClient();
  const handler = useRef(onError);
  handler.current = onError;
  useEffect(() => {
    if (!sessionId) return;
    return source.openAgentStream(sessionId, {
      onEvent: (event: AgentStreamEvent) => {
        if (event.type === 'session' && event.session) {
          client.setQueryData(queryKeys.agentSession(event.session.id), event.session);
          void client.invalidateQueries({ queryKey: queryKeys.agentSessions });
        } else if (event.type === 'error' && event.message) {
          handler.current?.(event.message);
        }
      },
    }).close;
  }, [client, sessionId, source]);
}
