import { Outlet } from 'react-router-dom';
import { AgentDock } from '../components/AgentDock';

/** Persistent API shell: the agent dock is mounted outside page components. */
export function ApiLayout() {
  return (
    <>
      <Outlet />
      <AgentDock />
    </>
  );
}
