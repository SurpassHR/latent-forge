import { useState } from 'react';
import { DATASET_TYPE_OPTIONS } from '../types/flow';

export const TYPE_GROUP_COLLAPSED_STORAGE_KEY = 'archive-collapsed-groups';

export interface TypeGroup<T> {
  key: string;
  label: string;
  entries: T[];
}

export function groupCollectionsByType<T>(
  items: T[],
  getType: (item: T) => string | null | undefined,
  options?: { preserveInputOrder?: boolean }
): TypeGroup<T>[] {
  if (options?.preserveInputOrder) {
    const metaByType = new Map(DATASET_TYPE_OPTIONS.map((meta) => [meta.type, meta]));
    const buckets = new Map<string, T[]>();
    for (const item of items) {
      const type = getType(item) || 'normal';
      const bucket = buckets.get(type);
      if (bucket) bucket.push(item);
      else buckets.set(type, [item]);
    }
    return Array.from(buckets.entries()).map(([key, entries]) => ({
      key,
      label: metaByType.get(key as (typeof DATASET_TYPE_OPTIONS)[number]['type'])?.label || key,
      entries,
    }));
  }
  const groups: TypeGroup<T>[] = [];
  for (const meta of DATASET_TYPE_OPTIONS) {
    const entries = items.filter((item) => (getType(item) || 'normal') === meta.type);
    if (entries.length > 0) {
      groups.push({ key: meta.type, label: meta.label, entries });
    }
  }
  return groups;
}

export function useCollapsedTypeGroups() {
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(() => {
    try {
      const stored = localStorage.getItem(TYPE_GROUP_COLLAPSED_STORAGE_KEY);
      return stored ? new Set(JSON.parse(stored)) : new Set();
    } catch {
      return new Set();
    }
  });

  const toggleGroupCollapse = (groupKey: string) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(groupKey)) {
        next.delete(groupKey);
      } else {
        next.add(groupKey);
      }
      try {
        localStorage.setItem(TYPE_GROUP_COLLAPSED_STORAGE_KEY, JSON.stringify([...next]));
      } catch {
        // Ignore storage quota or privacy-mode errors.
      }
      return next;
    });
  };

  return { collapsedGroups, toggleGroupCollapse };
}
