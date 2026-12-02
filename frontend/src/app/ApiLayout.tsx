import { Outlet } from 'react-router-dom';
import { AgentDock } from '../components/AgentDock';

/** Persistent API shell: the shared agent composer is mounted outside page components. */
export function ApiLayout() {
  return (
    <>
      <Outlet />
      <AgentDock />
    </>
  );
}
