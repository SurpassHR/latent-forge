import { Suspense } from 'react';
import { Outlet } from 'react-router-dom';
import { Loading } from '@xmsthc/studio-ui';
import { AgentDock } from '../components/AgentDock';

/** Persistent API shell: the shared agent composer is mounted outside page components. */
export function ApiLayout() {
  return (
    <>
      <Suspense fallback={<Loading label="正在加载页面…" />}>
        <Outlet />
      </Suspense>
      <AgentDock />
    </>
  );
}
