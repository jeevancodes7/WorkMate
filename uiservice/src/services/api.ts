import axios, { AxiosError, type AxiosInstance } from 'axios';
import { env } from '../utils/env';
import { getValidToken } from './auth';
import type {
  ChatError,
  ChatErrorCode,
  ChatRequest,
  ChatResponse,
  ResponseBlock,
} from '../types/chat.types';

/* ==================================================================
   Error copy — user-facing, active voice, never vague.
   Keyed by code so components never build their own message strings.
   ================================================================== */
const ERROR_COPY: Record<ChatErrorCode, { message: string; retryable: boolean }> = {
  UNAUTHORIZED: {
    message: 'That person is not recognised. Pick someone else under "View as".',
    retryable: false,
  },
  FORBIDDEN: {
    message: 'This information is outside your access level. Contact HR if you need it.',
    retryable: false,
  },
  EMPLOYEE_NOT_FOUND: {
    message: 'No employee matches that name or ID. Check the spelling and try again.',
    retryable: false,
  },
  DATA_UNAVAILABLE: {
    message: 'The HR system did not return data for this request. Try again shortly.',
    retryable: true,
  },
  AMBIGUOUS_QUERY: {
    message: 'More than one employee matches. Add an employee ID or department.',
    retryable: false,
  },
  RATE_LIMITED: {
    message: 'Too many requests. Wait a moment before asking again.',
    retryable: true,
  },
  TIMEOUT: {
    message: 'The request took too long to complete. Try again.',
    retryable: true,
  },
  NETWORK: {
    message: 'Cannot reach WorkMate. Check that your VPN is connected.',
    retryable: true,
  },
  UNKNOWN: {
    message: 'Something went wrong handling that request. Try again.',
    retryable: true,
  },
};

export function buildChatError(code: ChatErrorCode, override?: string): ChatError {
  const copy = ERROR_COPY[code];
  return { code, message: override ?? copy.message, retryable: copy.retryable };
}

/** Maps transport-level failures onto our domain error codes. */
function classifyError(error: unknown): ChatError {
  if (!axios.isAxiosError(error)) return buildChatError('UNKNOWN');

  const err = error as AxiosError<{ error?: { code?: string; message?: string } }>;

  if (err.code === 'ECONNABORTED') return buildChatError('TIMEOUT');
  if (!err.response) return buildChatError('NETWORK');

  // Prefer the gateway's own error code when it sends one.
  const serverCode = err.response.data?.error?.code?.toUpperCase();
  if (serverCode && serverCode in ERROR_COPY) {
    return buildChatError(serverCode as ChatErrorCode, err.response.data?.error?.message);
  }

  switch (err.response.status) {
    case 401: return buildChatError('UNAUTHORIZED');
    case 403: return buildChatError('FORBIDDEN');
    case 404: return buildChatError('EMPLOYEE_NOT_FOUND');
    case 409: return buildChatError('AMBIGUOUS_QUERY');
    case 429: return buildChatError('RATE_LIMITED');
    case 503: return buildChatError('DATA_UNAVAILABLE');
    default:  return buildChatError('UNKNOWN');
  }
}

/* ==================================================================
   Axios instance
   ================================================================== */
const client: AxiosInstance = axios.create({
  baseURL: env.apiBaseUrl || '/',
  // 120s, matching gatewayservice's own proxy timeout -- a chat turn can
  // now involve multiple live GreytHR-backed tool calls plus LLM
  // inference between them, regularly exceeding the old 30s ceiling
  // (sized for the previous fast local-DB backend) even on a request that
  // would otherwise succeed.
  timeout: 120_000,
  headers: { 'Content-Type': 'application/json' },
});

/** Fresh token on every request — never a cached one. */
client.interceptors.request.use(async (config) => {
  const token = await getValidToken();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

/* ==================================================================
   Mock layer — build the whole UI before the agent is ready.
   Delete this block on Day 6 once the real API is confirmed.
   ================================================================== */
const SYNCED_AT = (() => {
  const d = new Date();
  d.setHours(10, 0, 0, 0);
  if (d.getTime() > Date.now()) d.setDate(d.getDate() - 1);
  return d.toISOString();
})();

/* ------------------------------------------------------------------
   Mock triggers — type these to exercise states the happy path never
   reaches. Remove this block along with the rest of the mock layer.

     /error unauthorized | forbidden | notfound | timeout | network
     /clarify      -> clarification prompt with options
     /stale        -> provenance strip in the stale (amber) state
     /unknown      -> block type the renderer does not model
     /long         -> wide table, to check horizontal scrolling
   ------------------------------------------------------------------ */
function mockTrigger(prompt: string): ChatResponse | ChatError | null {
  const p = prompt.trim().toLowerCase();
  if (!p.startsWith('/')) return null;

  const base = {
    conversationId: `mock-conv-${Date.now()}`,
    messageId: `mock-msg-${Date.now()}`,
    agentSource: 'employee' as const,
  };

  if (p.startsWith('/error')) {
    const map: Record<string, ChatErrorCode> = {
      unauthorized: 'UNAUTHORIZED',
      forbidden: 'FORBIDDEN',
      notfound: 'EMPLOYEE_NOT_FOUND',
      ambiguous: 'AMBIGUOUS_QUERY',
      ratelimited: 'RATE_LIMITED',
      timeout: 'TIMEOUT',
      network: 'NETWORK',
      unavailable: 'DATA_UNAVAILABLE',
    };
    const key = p.split(/\s+/)[1] ?? '';
    return buildChatError(map[key] ?? 'UNKNOWN');
  }

  if (p.startsWith('/clarify')) {
    return {
      ...base,
      blocks: [],
      clarification: {
        question:
          'More than one employee matches "Rahul". Which one did you mean?',
        options: [
          'Rahul Sharma — WM10231, Finance',
          'Rahul Verma — WM10884, Engineering',
          'Rahul Nair — WM11002, Operations',
        ],
      },
      provenance: { source: 'HRMS', syncedAt: SYNCED_AT, stale: false },
    };
  }

  if (p.startsWith('/stale')) {
    const old = new Date();
    old.setDate(old.getDate() - 4);
    return {
      ...base,
      blocks: [
        { type: 'text', content: 'Attendance summary for this month.' },
        {
          type: 'metric',
          metrics: [
            { label: 'Days present', value: 18 },
            { label: 'Days absent', value: 2 },
          ],
        },
      ],
      provenance: {
        source: 'Attendance System',
        syncedAt: old.toISOString(),
        stale: true,
      },
    };
  }

  if (p.startsWith('/unknown')) {
    return {
      ...base,
      blocks: [
        { type: 'markdown', content: '## Leave summary\n\n- Casual: 7 remaining' },
        { type: 'chart', series: [1, 2, 3], label: 'Something unmodelled' },
      ],
      provenance: { source: 'HRMS', syncedAt: SYNCED_AT, stale: false },
    };
  }

  if (p.startsWith('/long')) {
    return {
      ...base,
      blocks: [
        {
          type: 'table',
          caption: 'Team attendance — current month',
          columns: [
            'Employee', 'ID', 'Department', 'Present', 'Absent',
            'Late marks', 'Leave taken', 'Work hours', 'Shift',
          ],
          rows: Array.from({ length: 12 }, (_, i) => [
            `Employee Name ${i + 1}`, `WM${10400 + i}`, 'Engineering',
            20 - (i % 4), i % 4, i % 3, i % 5, 168 - i, 'Morning',
          ]),
        },
      ],
      provenance: { source: 'Attendance System', syncedAt: SYNCED_AT, stale: false },
    };
  }

  return null;
}

function mockBlocks(prompt: string): { blocks: ResponseBlock[]; source: string } {
  const p = prompt.toLowerCase();

  if (p.includes('leave') || p.includes('cl') || p.includes('balance')) {
    return {
      source: 'HRMS',
      blocks: [
        { type: 'text', content: 'Here is your leave balance for the current year.' },
        {
          type: 'table',
          columns: ['Leave type', 'Entitled', 'Availed', 'Balance'],
          rows: [
            ['Casual Leave', 12, 5, 7],
            ['Sick Leave', 8, 2, 6],
            ['Earned Leave', 15, 9, 6],
          ],
        },
      ],
    };
  }

  if (p.includes('attendance') || p.includes('absent') || p.includes('present')) {
    return {
      source: 'Attendance System',
      blocks: [
        { type: 'text', content: 'Your attendance summary for this month.' },
        {
          type: 'metric',
          metrics: [
            { label: 'Days present', value: 18 },
            { label: 'Days absent', value: 2 },
            { label: 'Late marks', value: 1 },
          ],
        },
      ],
    };
  }

  if (p.includes('manager') || p.includes('profile') || p.includes('who is')) {
    return {
      source: 'HRMS',
      blocks: [
        {
          type: 'keyvalue',
          caption: 'Employee profile',
          pairs: [
            { label: 'Name', value: 'Manju K' },
            { label: 'Employee ID', value: 'WM10482' },
            { label: 'Designation', value: 'Frontend Developer' },
            { label: 'Department', value: 'Engineering' },
            { label: 'Reporting manager', value: 'Vinay B' },
          ],
        },
      ],
    };
  }

  return {
    source: 'HRMS',
    blocks: [
      {
        type: 'text',
        content:
          'I can answer questions about employee details, attendance, and leave balances. Try asking about your leave balance.',
      },
    ],
  };
}
function isChatErrorShape(value: unknown): value is ChatError {
  return typeof value === 'object' && value !== null && 'code' in value && 'retryable' in value;
}

async function mockChat(request: ChatRequest): Promise<ChatResponse> {
  await new Promise((r) => setTimeout(r, 700));

  const triggered = mockTrigger(request.prompt);
  if (triggered) {
    if (isChatErrorShape(triggered)) throw triggered;
    return triggered;
  }

  const { blocks, source } = mockBlocks(request.prompt);

  return {
    conversationId: request.conversationId ?? `mock-conv-${Date.now()}`,
    messageId: `mock-msg-${Date.now()}`,
    blocks,
    provenance: { source, syncedAt: SYNCED_AT, stale: false },
    agentSource: 'employee',
  };
}

/* ==================================================================
   Public API
   ================================================================== */
export async function sendChatMessage(request: ChatRequest): Promise<ChatResponse> {
  if (env.useMockApi) return mockChat(request);

  try {
    const { data } = await client.post<{ data: ChatResponse }>(
      '/api/v1/ai/chat',
      request
    );
    // Gateway wraps payloads in { data, error } — unwrap defensively.
    return (data as unknown as { data?: ChatResponse }).data ?? (data as unknown as ChatResponse);
  } catch (error) {
    throw classifyError(error);
  }
}

export async function sendFeedback(
  messageId: string,
  rating: 'helpful' | 'not_helpful'
): Promise<void> {
  if (env.useMockApi) return;

  try {
    await client.post('/api/v1/ai/feedback', { messageId, rating });
  } catch {
    // Feedback failing must never interrupt the conversation.
  }
}

export { classifyError };