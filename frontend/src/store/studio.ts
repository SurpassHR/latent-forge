import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export type Density = 'comfortable' | 'compact';
export type Theme = 'dark' | 'light';
export type ToastTone = 'default' | 'success' | 'danger';

export interface ToastAction {
  label: string;
  run: () => void | Promise<void>;
}

export interface ToastMessage {
  id: number;
  message: string;
  tone: ToastTone;
  action?: ToastAction;
  duration?: number;
}

interface StudioUiState {
  selection: string[];
  lastSelectedIndex: number;
  inspectorPinned: boolean;
  inspectorOpen: boolean;
  density: Density;
  theme: Theme;
  cropAspect: number;
  toasts: ToastMessage[];
  selectOnly: (file: string, index: number) => void;
  toggleSelection: (file: string, index: number, files: string[], add: boolean, range: boolean) => void;
  clearSelection: () => void;
  setInspectorPinned: (value: boolean) => void;
  setInspectorOpen: (value: boolean) => void;
  toggleInspector: () => void;
  setDensity: (density: Density) => void;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
  setCropAspect: (aspect: number) => void;
  pushToast: (toast: Omit<ToastMessage, 'id' | 'tone'> & { tone?: ToastTone }) => number;
  dismissToast: (id: number) => void;
}

let toastSequence = 0;
const toastTimers = new Map<number, ReturnType<typeof setTimeout>>();

export function selectionBetween(files: string[], fromIndex: number, toIndex: number): string[] {
  if (fromIndex < 0 || toIndex < 0) return [];
  const start = Math.min(fromIndex, toIndex);
  const end = Math.max(fromIndex, toIndex);
  return files.slice(start, end + 1);
}

export const useStudioStore = create<StudioUiState>()(
  persist(
    (set, get) => ({
      selection: [],
      lastSelectedIndex: -1,
      inspectorPinned: false,
      inspectorOpen: true,
      density: 'comfortable',
      theme: 'dark',
      cropAspect: 1,
      toasts: [],
      selectOnly: (file, index) => set({ selection: [file], lastSelectedIndex: index }),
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
      setInspectorPinned: (inspectorPinned) => set({ inspectorPinned, inspectorOpen: inspectorPinned || get().inspectorOpen }),
      setInspectorOpen: (inspectorOpen) => set({ inspectorOpen }),
      toggleInspector: () => set({ inspectorOpen: !get().inspectorOpen }),
      setDensity: (density) => set({ density }),
      setTheme: (theme) => set({ theme }),
      toggleTheme: () => set({ theme: get().theme === 'dark' ? 'light' : 'dark' }),
      setCropAspect: (cropAspect) => set({ cropAspect }),
      pushToast: ({ message, tone = 'default', action, duration = 5000 }) => {
        const id = ++toastSequence;
        set({ toasts: [...get().toasts, { id, message, tone, action, duration }] });
        const timer = setTimeout(() => get().dismissToast(id), duration);
        toastTimers.set(id, timer);
        return id;
      },
      dismissToast: (id) => {
        const timer = toastTimers.get(id);
        if (timer) clearTimeout(timer);
        toastTimers.delete(id);
        set({ toasts: get().toasts.filter((toast) => toast.id !== id) });
      },
    }),
    {
      name: 'lora-studio-ui',
      partialize: (state) => ({
        inspectorPinned: state.inspectorPinned,
        inspectorOpen: state.inspectorOpen,
        density: state.density,
        theme: state.theme,
        cropAspect: state.cropAspect,
      }),
    },
  ),
);
