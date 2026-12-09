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
  reviewFolders: (name: string) => ['review-folders', name] as const,
  settings: ['settings'] as const,
  presets: ['presets'] as const,
  schemes: ['schemes'] as const,
  server: ['server'] as const,
  version: ['version'] as const,
  upscale: (name: string) => ['upscale', name] as const,
  crop: (name: string) => ['crop', name] as const,
  comfyConfig: ['comfy-config'] as const,
  comfy: (url: string) => ['comfy', url] as const,
  raw: (name: string) => ['raw', name] as const,
  agentStatus: ['agent-status'] as const,
  agentMcp: ['agent-mcp'] as const,
  agentModels: ['agent-models'] as const,
  agentAuth: ['agent-auth'] as const,
  agentSessions: ['agent-sessions'] as const,
  agentSession: (id: string) => ['agent-session', id] as const,
  modelProviders: ['model-providers'] as const,
  modelSettings: (providerId = '') => ['model-settings', providerId] as const,
  fizgig: ['fizgig'] as const,
  fizgigProcess: ['fizgig-process'] as const,
  modalRuntime: ['modal-runtime'] as const,
  captionBackend: ['caption-backend'] as const,
  trainingQueue: ['training-queue'] as const,
  workflows: ['workflows'] as const,
  workflow: (id: string) => ['workflow', id] as const,
};
