import { create } from 'zustand';
import { loadPeople, rememberedPerson, setCurrentPerson } from '../services/auth';
import { useChatStore } from './chatStore';
import type { AuthUser } from '../types/auth.types';

interface AuthStore {
  people: AuthUser[];
  user: AuthUser | null;
  failed: boolean;
  load: () => Promise<void>;
  viewAs: (employeeId: string) => void;
}

export const useAuthStore = create<AuthStore>((set, get) => ({
  people: [],
  user: null,
  failed: false,

  load: async () => {
    set({ failed: false });
    try {
      const people = await loadPeople();
      const user = people.find((p) => p.employeeId === rememberedPerson()) ?? people[0];
      setCurrentPerson(user.employeeId);
      set({ people, user });
    } catch {
      set({ failed: true });
    }
  },

  viewAs: (employeeId) => {
    const user = get().people.find((p) => p.employeeId === employeeId);
    if (!user) return;
    setCurrentPerson(employeeId);
    // A conversation belongs to one person, so switching starts a new one.
    useChatStore.getState().reset();
    set({ user });
  },
}));
