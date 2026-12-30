export type MessageAuthor = 'user' | 'agent' | 'system';

export type MessageStatus = 'sending' | 'sent' | 'failed';

/** Which agent handled the request — per the SAD build order. */
export type AgentSource = 'employee' | 'attendance' | 'leave' | 'unknown';

/* ----------------------------------------------------------
   Structured response blocks
   The agent may return prose, a table, a list, or KPI values.
   ---------------------------------------------------------- */

export interface TextBlock {
  type: 'text';
  content: string;
}

export interface TableBlock {
  type: 'table';
  caption?: string;
  columns: string[];
  rows: (string | number | null)[][];
}

export interface ListBlock {
  type: 'list';
  caption?: string;
  items: string[];
}

export interface KeyValueBlock {
  type: 'keyvalue';
  caption?: string;
  pairs: { label: string; value: string | number | null }[];
}

export interface MetricBlock {
  type: 'metric';
  metrics: { label: string; value: string | number; unit?: string }[];
}

/** Escape hatch: renders as prose when the agent sends a shape we don't model. */
export interface UnknownBlock {
  type: string;
  [key: string]: unknown;
}

export type KnownBlock = TextBlock | TableBlock | ListBlock | KeyValueBlock | MetricBlock;
export type ResponseBlock = KnownBlock | UnknownBlock;

/* ----------------------------------------------------------
   Provenance — the trust layer
   ---------------------------------------------------------- */

export interface Provenance {
  /** Source system, e.g. "HRMS", "Attendance System". */
  source: string;
  /** ISO timestamp of the last successful data sync. */
  syncedAt: string | null;
  /** True when data is older than the expected daily sync window. */
  stale?: boolean;
}

/* ----------------------------------------------------------
   Errors — mapped from gateway error codes
   ---------------------------------------------------------- */

export type ChatErrorCode =
  | 'UNAUTHORIZED'
  | 'FORBIDDEN'
  | 'EMPLOYEE_NOT_FOUND'
  | 'DATA_UNAVAILABLE'
  | 'AMBIGUOUS_QUERY'
  | 'RATE_LIMITED'
  | 'TIMEOUT'
  | 'NETWORK'
  | 'UNKNOWN';

export interface ChatError {
  code: ChatErrorCode;
  message: string;
  /** Whether the UI should offer a retry action. */
  retryable: boolean;
}

/* ----------------------------------------------------------
   Messages
   ---------------------------------------------------------- */

export interface ChatMessage {
  id: string;
  author: MessageAuthor;
  createdAt: string;
  status: MessageStatus;

  /** Present on user messages. */
  text?: string;

  /** Present on agent messages. */
  blocks?: ResponseBlock[];
  provenance?: Provenance;
  agentSource?: AgentSource;

  /** Agent needs more information before it can answer. */
  clarification?: {
    question: string;
    options?: string[];
  };

  error?: ChatError;
  feedback?: 'helpful' | 'not_helpful' | null;
}

/* ----------------------------------------------------------
   API contract — provisional, confirm with Kavin
   ---------------------------------------------------------- */

export interface ChatRequest {
  prompt: string;
  conversationId: string | null;
}

export interface ChatResponse {
  conversationId: string;
  messageId: string;
  blocks: ResponseBlock[];
  provenance?: Provenance;
  agentSource?: AgentSource;
  clarification?: { question: string; options?: string[] };
}

export interface ChatState {
  conversationId: string | null;
  messages: ChatMessage[];
  isSending: boolean;
  error: ChatError | null;
}