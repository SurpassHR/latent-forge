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

export function useTrainingQueue() {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.trainingQueue,
    queryFn: () => source.getTrainingQueue(),
    refetchInterval: 3_000,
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

export function useAgentSessions(enabled = true) {
  const source = useStudioSource();
  return useQuery({
    queryKey: queryKeys.agentSessions,
    queryFn: () => source.listAgentSessions(),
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
