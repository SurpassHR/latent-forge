import { createContext, useContext, type ReactNode } from 'react';
import { apiDataSource } from '../api/client';
import type { StudioDataSource } from '../api/source';

const DataSourceContext = createContext<StudioDataSource>(apiDataSource);

export function DataSourceProvider({ source, children }: { source: StudioDataSource; children: ReactNode }) {
  return <DataSourceContext.Provider value={source}>{children}</DataSourceContext.Provider>;
}

export function useStudioSource(): StudioDataSource {
  return useContext(DataSourceContext);
}
