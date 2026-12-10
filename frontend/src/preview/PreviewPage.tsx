import { Suspense, useMemo } from 'react';
import { Outlet } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Loading } from '@xmsthc/studio-ui';
import { DataSourceProvider } from '../app/DataSourceContext';
import { PreviewProvider } from '../app/PreviewContext';
import { AgentDock } from '../components/AgentDock';
import { createPreviewDataSource } from './previewSource';

export function PreviewPage() {
  const source = useMemo(() => createPreviewDataSource(), []);
  const client = useMemo(() => new QueryClient({
    defaultOptions: {
      queries: { staleTime: 2_000, retry: 0, refetchOnWindowFocus: false },
    },
  }), []);

  return (
    <DataSourceProvider source={source}>
      <QueryClientProvider client={client}>
        <PreviewProvider value>
          <Suspense fallback={<Loading label="正在加载页面…" />}>
            <Outlet />
          </Suspense>
          <AgentDock />
        </PreviewProvider>
      </QueryClientProvider>
    </DataSourceProvider>
  );
}
