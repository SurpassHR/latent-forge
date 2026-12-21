import { useCallback, useState } from 'react';

/**
 * State helper for per-job (or per-dataset-group) keyed maps such as
 * `continueExtraByJob` and `selectedLoraFileByJob`.
 */
export function useTrainingJobMap<T>() {
  const [map, setMap] = useState<Record<string, T>>({});
  const setEntry = useCallback((key: string, value: T) => {
    setMap((prev) => ({ ...prev, [key]: value }));
  }, []);
  return { map, setMap, setEntry } as const;
}
