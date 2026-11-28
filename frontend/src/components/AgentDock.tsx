import { lazy, Suspense } from 'react';

const AgentPanel = lazy(() => import('./AgentPanel').then((module) => ({ default: module.AgentPanel })));

/** Mount once per app layout so the temporary conversation survives routes. */
export function AgentDock() {
  return (
    <Suspense fallback={null}>
      <AgentPanel />
    </Suspense>
  );
}
