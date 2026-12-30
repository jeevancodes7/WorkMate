import { useEffect, useRef } from 'react';
import MessageBubble from './MessageBubble';
import LoadingSpinner from '../common/LoadingSpinner';
import { SparkIcon } from '../common/icons';
import type { ChatMessage } from '../../types/chat.types';

interface Props {
  messages: ChatMessage[];
  isSending: boolean;
  emptyState: React.ReactNode;
  /** Displayed above each agent answer. */
  agentName?: string;
  onRetry: () => void;
  onRate: (id: string, rating: 'helpful' | 'not_helpful') => void;
  onClarify: (value: string) => void;
}

export default function ChatWindow({
  messages,
  isSending,
  emptyState,
  agentName = 'WorkMate',
  onRetry,
  onRate,
  onClarify,
}: Props) {
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, isSending]);

  if (messages.length === 0) {
    return <div className="chat-window chat-window--empty">{emptyState}</div>;
  }

  return (
    <div className="chat-window scroll-y">
      <ul className="msg-list">
        {messages.map((message) => (
          <MessageBubble
            key={message.id}
            message={message}
            agentName={agentName}
            onRetry={onRetry}
            onRate={message.author === 'agent' && !message.error ? onRate : undefined}
            onClarify={onClarify}
            busy={isSending}
          />
        ))}

        {isSending && (
          <li className="msg msg--agent">
            <div className="agent-head agent-head--busy">
              <span className="agent-head__avatar" aria-hidden="true">
                <SparkIcon />
              </span>
              <span className="agent-head__name">{agentName}</span>
            </div>
            <div className="bubble bubble--thinking">
              <LoadingSpinner label="Checking HR records…" />
            </div>
          </li>
        )}
      </ul>
      <div ref={endRef} />
    </div>
  );
}
