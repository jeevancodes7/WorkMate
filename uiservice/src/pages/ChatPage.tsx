import { useCallback, useEffect, useState } from 'react';
import { useAuthStore } from '../store/authStore';
import { useChat } from '../hooks/useChat';
import ChatWindow from '../components/chat/ChatWindow';
import InputBar from '../components/chat/InputBar';
import ThemeToggle from '../components/common/ThemeToggle';
import {
  ChatIcon,
  CloseIcon,
  PlusIcon,
  SidebarIcon,
  SparkIcon,
} from '../components/common/icons';
import type { UserRole } from '../types/auth.types';

/** Starter prompts per role. */
const PROMPTS: Record<UserRole, string[]> = {
  employee: [
    'What is my leave balance?',
    'Show my attendance this month',
    'Who is my reporting manager?',
    'Show my employee profile',
  ],
  manager: [
    'Who on my team is absent today?',
    'Show my team attendance this month',
    'Who is on leave next week?',
    'List my direct reports',
  ],
  hod: [
    'Show department attendance today',
    'Who is on leave in my department?',
    'List managers in my department',
    'Show department headcount',
  ],
  hr: [
    'How many employees are on leave today?',
    'Show organisation attendance today',
    'Find employee by ID',
    'Which departments do we have?',
  ],
  executive: [
    'Show organisation headcount',
    'Show attendance summary by department',
    'Show leave trends this quarter',
  ],
};

const AGENT_NAME = 'WorkMate';
const SIDEBAR_KEY = 'wm-hr-sidebar';

/** Initials for the profile avatar — falls back to a neutral mark. */
function initials(name?: string): string {
  if (!name) return '·';
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]?.toUpperCase() ?? '').join('') || '·';
}

export default function ChatPage() {
  const { user, people, viewAs } = useAuthStore();
  const { messages, isSending, send, retryLast, rate, reset } = useChat();

  const role = user?.role ?? 'employee';
  const prompts = PROMPTS[role];

  /* ---- Sidebar presentation state (desktop collapse / mobile drawer) ---- */
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(SIDEBAR_KEY) === 'collapsed';
    } catch {
      return false;
    }
  });
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_KEY, collapsed ? 'collapsed' : 'expanded');
    } catch {
      /* storage may be unavailable — the toggle still works for this session */
    }
  }, [collapsed]);

  /* Escape closes the mobile drawer, matching the overlay convention. */
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setDrawerOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [drawerOpen]);

  const closeDrawer = useCallback(() => setDrawerOpen(false), []);

  /* Sending from the drawer should hand the screen back to the conversation. */
  const sendAndClose = useCallback(
    (text: string) => {
      closeDrawer();
      send(text);
    },
    [closeDrawer, send]
  );

  const startNew = useCallback(() => {
    closeDrawer();
    reset();
  }, [closeDrawer, reset]);

  /* The title of the conversation in progress, taken from its opening
     question. There is no stored history yet, so the list shows only
     the live conversation rather than inventing past ones. */
  const firstUserMessage = messages.find((m) => m.author === 'user')?.text;
  const hasConversation = messages.length > 0;

  const emptyState = (
    <div className="empty">
      <span className="empty__mark" aria-hidden="true">
        <SparkIcon />
      </span>
      <h2 className="empty__title">How can I help you?</h2>
      <p className="empty__body">
        Ask about leave, attendance, or employee details in your own words —
        or start from one of these.
      </p>
      <ul className="empty__prompts">
        {prompts.map((prompt) => (
          <li key={prompt}>
            <button
              type="button"
              className="prompt-card"
              disabled={isSending}
              onClick={() => send(prompt)}
            >
              {prompt}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );

  const shellClass = [
    'app-shell',
    collapsed ? 'is-collapsed' : '',
    drawerOpen ? 'is-open' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <div className={shellClass}>
      {drawerOpen && <div className="scrim" onClick={closeDrawer} aria-hidden="true" />}

      <aside className="sidebar" aria-label="Conversations and shortcuts">
        <div className="sidebar__head">
          <div className="sidebar__brand">
            <span className="sidebar__logo" aria-hidden="true">
              <SparkIcon />
            </span>
            <span className="sidebar__brand-text">
              <span className="sidebar__product">{AGENT_NAME}</span>
              <span className="sidebar__org">Ask about people, leave and attendance</span>
            </span>
          </div>

          {/* Same slot, two jobs: it closes the drawer on mobile, where the
              desktop collapse has no meaning, and collapses the rail otherwise. */}
          <button
            type="button"
            className="icon-btn"
            onClick={() => (drawerOpen ? closeDrawer() : setCollapsed((c) => !c))}
            title={drawerOpen ? 'Close menu' : collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-label={drawerOpen ? 'Close menu' : collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={drawerOpen || !collapsed}
          >
            {drawerOpen ? <CloseIcon /> : <SidebarIcon />}
          </button>
        </div>

        <button
          type="button"
          className="sidebar__new"
          onClick={startNew}
          disabled={isSending}
          title="New chat"
        >
          <PlusIcon />
          <span>New chat</span>
        </button>

        <div className="sidebar__body">
          <section>
            <p className="sidebar__group-label">Today</p>
            {hasConversation ? (
              <ul className="conv-list">
                <li>
                  <button
                    type="button"
                    className="conv-item is-active"
                    onClick={closeDrawer}
                    title={firstUserMessage ?? 'Current conversation'}
                    aria-current="true"
                  >
                    <ChatIcon />
                    <span className="conv-item__label">
                      {firstUserMessage ?? 'Current conversation'}
                    </span>
                  </button>
                </li>
              </ul>
            ) : (
              <p className="conv-empty">No conversation yet. Ask a question to begin.</p>
            )}
          </section>

          <section>
            <p className="sidebar__group-label">Suggested</p>
            <ul className="side-prompts">
              {prompts.map((prompt) => (
                <li key={prompt}>
                  <button
                    type="button"
                    className="side-prompt"
                    disabled={isSending}
                    onClick={() => sendAndClose(prompt)}
                  >
                    {prompt}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </div>

        <div className="sidebar__foot">
          <div className="side-user" title={user?.displayName}>
            <span className="side-user__avatar" aria-hidden="true">
              {initials(user?.displayName)}
            </span>
            <span className="side-user__text">
              <span className="side-user__name">{user?.displayName}</span>
              <span className="side-user__meta data">
                {user?.employeeId ?? '—'}
                {user?.department ? ` · ${user.department}` : ''}
              </span>
            </span>
          </div>

          <ThemeToggle variant="row" />
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <button
            type="button"
            className="icon-btn topbar__menu"
            onClick={() => setDrawerOpen((o) => !o)}
            title={drawerOpen ? 'Close menu' : 'Open menu'}
            aria-label={drawerOpen ? 'Close menu' : 'Open menu'}
            aria-expanded={drawerOpen}
          >
            {drawerOpen ? <CloseIcon /> : <SidebarIcon />}
          </button>

          <div className="topbar__agent">
            <span className="topbar__mark" aria-hidden="true">
              <SparkIcon />
            </span>
            <h1 className="topbar__title">{AGENT_NAME}</h1>
          </div>

          <span className="topbar__spacer" />

          <label className="topbar__status topbar__view-as">
            <span>View as</span>
            <select
              className="topbar__select"
              value={user?.employeeId}
              disabled={isSending}
              onChange={(e) => viewAs(e.target.value)}
            >
              {people.map((p) => (
                <option key={p.employeeId} value={p.employeeId}>
                  {p.displayName} — {p.designation} ({p.role})
                </option>
              ))}
            </select>
          </label>

          <div className="topbar__end">
            <ThemeToggle />
          </div>
        </header>

        <ChatWindow
          messages={messages}
          isSending={isSending}
          emptyState={emptyState}
          agentName={AGENT_NAME}
          onRetry={retryLast}
          onRate={rate}
          onClarify={send}
        />

        <InputBar onSend={send} disabled={isSending} />
      </main>
    </div>
  );
}
