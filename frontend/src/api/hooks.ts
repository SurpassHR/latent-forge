import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import type { JobEvent } from './types';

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
