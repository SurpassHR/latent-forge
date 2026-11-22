import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 4_000,
      retry: 1,
      refetchOnWindowFocus: true,
    },
    mutations: {
      retry: 0,
    },
  },
});

export const queryKeys = {
  datasets: ['datasets'] as const,
  dataset: (name: string) => ['dataset', name] as const,
  jobs: ['jobs'] as const,
  job: (id: string) => ['job', id] as const,
  review: (id: string) => ['review', id] as const,
  settings: ['settings'] as const,
  presets: ['presets'] as const,
  server: ['server'] as const,
  version: ['version'] as const,
  upscale: (name: string) => ['upscale', name] as const,
  comfy: (url: string) => ['comfy', url] as const,
  raw: (name: string) => ['raw', name] as const,
  agentStatus: ['agent-status'] as const,
  agentSessions: ['agent-sessions'] as const,
  agentSession: (id: string) => ['agent-session', id] as const,
  fizgig: ['fizgig'] as const,
  trainingQueue: ['training-queue'] as const,
};
