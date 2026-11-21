import { create } from 'zustand';

interface AgentUiState {
  open: boolean;
  historyOpen: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
  setHistoryOpen: (open: boolean) => void;
}

export const useAgentStore = create<AgentUiState>((set, get) => ({
  open: false,
  historyOpen: false,
  setOpen: (open) => set({ open }),
  toggle: () => set({ open: !get().open }),
  setHistoryOpen: (historyOpen) => set({ historyOpen }),
}));
