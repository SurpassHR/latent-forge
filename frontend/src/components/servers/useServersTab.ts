import { useCallback, useState } from 'react';
import type { ServerKind } from '../../types/flow';
import { readStoredServersTab, SERVERS_TAB_STORAGE_KEY } from './serverConfigDefaults';

export function useServersTab() {
  const [activeTab, setActiveTabState] = useState<'all' | ServerKind>(() => readStoredServersTab());
  const setActiveTab = useCallback((next: 'all' | ServerKind) => {
    setActiveTabState(next);
    if (typeof window !== 'undefined') {
      try {
        window.localStorage.setItem(SERVERS_TAB_STORAGE_KEY, next);
      } catch {
        // Ignore storage errors.
      }
    }
  }, []);
  return { activeTab, setActiveTab };
}
