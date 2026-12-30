import { create } from 'zustand';
import type {
  ChatError,
  ChatMessage,
  ChatResponse,
  ChatState,
} from '../types/chat.types';

function newId(): string {
  return `m-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
}

interface ChatStore extends ChatState {
  addUserMessage: (text: string) => string;
  markUserMessage: (id: string, status: ChatMessage['status']) => void;
  addAgentResponse: (response: ChatResponse) => void;
  addAgentError: (error: ChatError) => void;
  setSending: (value: boolean) => void;
  setFeedback: (messageId: string, rating: 'helpful' | 'not_helpful') => void;
  clearError: () => void;
  reset: () => void;
}

export const useChatStore = create<ChatStore>((set) => ({
  conversationId: null,
  messages: [],
  isSending: false,
  error: null,

  addUserMessage: (text) => {
    const id = newId();
    set((s) => ({
      error: null,
      messages: [
        ...s.messages,
        {
          id,
          author: 'user',
          createdAt: new Date().toISOString(),
          status: 'sending',
          text,
        },
      ],
    }));
    return id;
  },

  markUserMessage: (id, status) =>
    set((s) => ({
      messages: s.messages.map((m) => (m.id === id ? { ...m, status } : m)),
    })),

  addAgentResponse: (response) =>
    set((s) => ({
      conversationId: response.conversationId,
      messages: [
        ...s.messages,
        {
          id: response.messageId || newId(),
          author: 'agent',
          createdAt: new Date().toISOString(),
          status: 'sent',
          blocks: response.blocks,
          provenance: response.provenance,
          agentSource: response.agentSource,
          clarification: response.clarification,
          feedback: null,
        },
      ],
    })),

  addAgentError: (error) =>
    set((s) => ({
      error,
      messages: [
        ...s.messages,
        {
          id: newId(),
          author: 'agent',
          createdAt: new Date().toISOString(),
          status: 'sent',
          error,
        },
      ],
    })),

  setSending: (value) => set({ isSending: value }),

  setFeedback: (messageId, rating) =>
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, feedback: rating } : m
      ),
    })),

  clearError: () => set({ error: null }),

  reset: () =>
    set({ conversationId: null, messages: [], isSending: false, error: null }),
}));