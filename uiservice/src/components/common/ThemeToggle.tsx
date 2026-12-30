/**
 * Light/dark switch. Presentation only — it sets `data-theme` on <html>
 * and remembers the choice in localStorage. No application state, no API.
 * index.html applies the stored value before paint so there is no flash.
 */
import { useEffect, useState } from 'react';
import { MoonIcon, SunIcon } from './icons';

type Theme = 'light' | 'dark';
const KEY = 'wm-hr-theme';

function readTheme(): Theme {
  try {
    const stored = localStorage.getItem(KEY);
    if (stored === 'light' || stored === 'dark') return stored;
  } catch {
    /* storage may be unavailable (private mode) — fall through */
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute('content', theme === 'dark' ? '#0C0E12' : '#F7F7F8');
}

interface Props {
  /** 'icon' for the header, 'row' for the sidebar footer. */
  variant?: 'icon' | 'row';
}

export default function ThemeToggle({ variant = 'icon' }: Props) {
  const [theme, setTheme] = useState<Theme>(() =>
    document.documentElement.dataset.theme === 'dark' ? 'dark' : readTheme()
  );

  useEffect(() => {
    applyTheme(theme);
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  const next = theme === 'dark' ? 'light' : 'dark';
  const label = `Switch to ${next} mode`;

  if (variant === 'row') {
    return (
      <button
        type="button"
        className="side-action"
        onClick={() => setTheme(next)}
        title={label}
        aria-label={label}
      >
        <span className="side-action__icon" aria-hidden="true">
          {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
        </span>
        <span className="side-action__label">{theme === 'dark' ? 'Light mode' : 'Dark mode'}</span>
      </button>
    );
  }

  return (
    <button
      type="button"
      className="icon-btn"
      onClick={() => setTheme(next)}
      title={label}
      aria-label={label}
    >
      {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
    </button>
  );
}
