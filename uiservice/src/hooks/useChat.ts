import { useCallback } from 'react';
import { useChatStore } from '../store/chatStore';
import { sendChatMessage, sendFeedback, buildChatError } from '../services/api';
import type { ChatError } from '../types/chat.types';

function isChatError(value: unknown): value is ChatError {
  return typeof value === 'object' && value !== null && 'code' in value;
}

export function useChat() {
  const {
    conversationId,
    messages,
    isSending,
    error,
    addUserMessage,
    markUserMessage,
    addAgentResponse,
    addAgentError,
    setSending,
    setFeedback,
    clearError,
    reset,
  } = useChatStore();

  const send = useCallback(
    async (rawPrompt: string) => {
      const prompt = rawPrompt.trim();
      if (!prompt || isSending) return;

      const localId = addUserMessage(prompt);
      setSending(true);

      try {
        const response = await sendChatMessage({
          prompt,
          conversationId: useChatStore.getState().conversationId,
        });
        markUserMessage(localId, 'sent');
        addAgentResponse(response);
      } catch (err: unknown) {
        markUserMessage(localId, 'failed');
        addAgentError(isChatError(err) ? err : buildChatError('UNKNOWN'));
      } finally {
        setSending(false);
      }
    },
    [isSending, addUserMessage, markUserMessage, addAgentResponse, addAgentError, setSending]
  );

  /** Re-sends the most recent user prompt. Used by the retry action. */
  const retryLast = useCallback(() => {
    const lastUser = [...useChatStore.getState().messages]
      .reverse()
      .find((m) => m.author === 'user' && m.text);
    if (lastUser?.text) void send(lastUser.text);
  }, [send]);

  const rate = useCallback(
    (messageId: string, rating: 'helpful' | 'not_helpful') => {
      setFeedback(messageId, rating);
      void sendFeedback(messageId, rating);
    },
    [setFeedback]
  );

  return {
    conversationId,
    messages,
    isSending,
    error,
    send,
    retryLast,
    rate,
    clearError,
    reset,
    isEmpty: messages.length === 0,
  };
}