import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import {
  DEFAULT_CROP_ASPECT,
  normalizeCropAspectSetting,
  type CropAspectSetting,
} from '../lib/crop';

interface StudioWorkspaceState {
  selection: string[];
  lastSelectedIndex: number;
  cropAspect: CropAspectSetting;
  selectOnly: (file: string, index: number) => void;
  selectMany: (files: string[]) => void;
  toggleSelection: (file: string, index: number, files: string[], add: boolean, range: boolean) => void;
  clearSelection: () => void;
  setCropAspect: (aspect: CropAspectSetting) => void;
}

export function selectionBetween(files: string[], fromIndex: number, toIndex: number): string[] {
  if (fromIndex < 0 || toIndex < 0) return [];
  const start = Math.min(fromIndex, toIndex);
  const end = Math.max(fromIndex, toIndex);
  return files.slice(start, end + 1);
}

export const useStudioStore = create<StudioWorkspaceState>()(
  persist(
    (set, get) => ({
      selection: [],
      lastSelectedIndex: -1,
      cropAspect: DEFAULT_CROP_ASPECT,
      selectOnly: (file, index) => set({ selection: [file], lastSelectedIndex: index }),
      selectMany: (files) => {
        const unique = Array.from(new Set(files));
        set({ selection: unique, lastSelectedIndex: unique.length - 1 });
      },
      toggleSelection: (file, index, files, add, range) => {
        const state = get();
        if (range && state.lastSelectedIndex >= 0) {
          const selected = selectionBetween(files, state.lastSelectedIndex, index);
          set({
            selection: Array.from(new Set([...state.selection, ...selected])),
            lastSelectedIndex: index,
          });
          return;
        }
        if (!add) {
          set({ selection: [file], lastSelectedIndex: index });
          return;
        }
        const selected = new Set(state.selection);
        if (selected.has(file)) selected.delete(file);
        else selected.add(file);
        set({ selection: [...selected], lastSelectedIndex: index });
      },
      clearSelection: () => set({ selection: [], lastSelectedIndex: -1 }),
      setCropAspect: (cropAspect) => set({ cropAspect }),
    }),
    {
      name: 'lora-studio-workspace',
      version: 1,
      migrate: (persistedState) => {
        const persisted = persistedState as Partial<StudioWorkspaceState> | undefined;
        return {
          ...persisted,
          cropAspect: normalizeCropAspectSetting(persisted?.cropAspect),
        };
      },
      partialize: (state) => ({ cropAspect: state.cropAspect }),
    },
  ),
);
