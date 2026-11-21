import { QueryClientProvider } from '@tanstack/react-query';
import { RouterProvider } from 'react-router-dom';
import { queryClient } from './query';
import { router } from './router';
import { DataSourceProvider } from './DataSourceContext';
import { apiDataSource } from '../api/client';

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <DataSourceProvider source={apiDataSource}>
        <RouterProvider router={router} />
      </DataSourceProvider>
    </QueryClientProvider>
  );
}
