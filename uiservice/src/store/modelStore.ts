/**
 * uiservice/src/store/modelStore.ts
 *
 * Zustand store for the selected LLM model.
 * Persists to sessionStorage so it survives page refreshes
 * but resets when the browser tab is closed.
 */
import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';

export type ModelId = 'cerebro-llm' | 'gpt-oss-120b';

interface ModelStore {
  selectedModel: ModelId;
  setModel: (model: ModelId) => void;
}

export const useModelStore = create<ModelStore>()(
  persist(
    (set) => ({
      selectedModel: 'cerebro-llm',
      setModel: (model) => set({ selectedModel: model }),
    }),
    {
      name: 'wm-hr-model',
      storage: createJSONStorage(() => sessionStorage),
    }
  )
);
