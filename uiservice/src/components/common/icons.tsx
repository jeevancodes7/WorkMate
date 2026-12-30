/**
 * Shared icon set — one consistent outline style (24px grid, 1.75 stroke,
 * rounded caps) so every control in the product reads as the same family.
 * Purely presentational: icons take no props beyond standard SVG ones.
 */
import type { SVGProps } from 'react';

type P = SVGProps<SVGSVGElement>;

const base = {
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.75,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
  'aria-hidden': true,
};

/** The agent mark — a four-point spark. Used for brand, avatar and empty state. */
export function SparkIcon(props: P) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path
        d="M12 2.6c.4 3.9 1.7 6.4 3.4 7.8 1.2 1 3 1.4 6 1.6-3 .2-4.8.6-6 1.6-1.7 1.4-3 3.9-3.4 7.8-.4-3.9-1.7-6.4-3.4-7.8-1.2-1-3-1.4-6-1.6 3-.2 4.8-.6 6-1.6C10.3 9 11.6 6.5 12 2.6Z"
        fill="currentColor"
      />
      <path
        d="M18.9 2.4c.2 1.6.7 2.6 1.4 3.2.5.4 1.3.6 2.5.7-1.2.1-2 .3-2.5.7-.7.6-1.2 1.6-1.4 3.2-.2-1.6-.7-2.6-1.4-3.2-.5-.4-1.3-.6-2.5-.7 1.2-.1 2-.3 2.5-.7.7-.6 1.2-1.6 1.4-3.2Z"
        fill="currentColor"
        opacity=".55"
      />
    </svg>
  );
}

export function MenuIcon(props: P) {
  return <svg {...base} {...props}><path d="M3.5 6.5h17M3.5 12h17M3.5 17.5h17" /></svg>;
}

export function SidebarIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <rect x="3" y="4.5" width="18" height="15" rx="3" />
      <path d="M9.5 4.5v15" />
    </svg>
  );
}

export function PlusIcon(props: P) {
  return <svg {...base} {...props}><path d="M12 5v14M5 12h14" /></svg>;
}

export function CloseIcon(props: P) {
  return <svg {...base} {...props}><path d="M6 6l12 12M18 6L6 18" /></svg>;
}

export function SunIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.6v2M12 19.4v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M2.6 12h2M19.4 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4" />
    </svg>
  );
}

export function MoonIcon(props: P) {
  return <svg {...base} {...props}><path d="M20.5 14.3A8.6 8.6 0 0 1 9.7 3.5a8.6 8.6 0 1 0 10.8 10.8Z" /></svg>;
}

export function LogoutIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M15 4.5h2.5A2.5 2.5 0 0 1 20 7v10a2.5 2.5 0 0 1-2.5 2.5H15" />
      <path d="M10 8.5 6.5 12 10 15.5M6.5 12H15" />
    </svg>
  );
}

export function SendIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M12 19V5M12 5 6 11M12 5l6 6" />
    </svg>
  );
}

export function RetryIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M20 12a8 8 0 1 1-2.6-5.9M20 4v4h-4" />
    </svg>
  );
}

export function CopyIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <rect x="9" y="9" width="11" height="11" rx="2.5" />
      <path d="M15 6.5A2.5 2.5 0 0 0 12.5 4H6.5A2.5 2.5 0 0 0 4 6.5v6A2.5 2.5 0 0 0 6.5 15" />
    </svg>
  );
}

export function CheckIcon(props: P) {
  return <svg {...base} {...props}><path d="M4.5 12.5 9.5 17.5 19.5 7" /></svg>;
}

export function ChatIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M20.5 11.5a7.5 7.5 0 0 1-10.9 6.7L4.5 19.5l1.3-5.1A7.5 7.5 0 1 1 20.5 11.5Z" />
    </svg>
  );
}

export function AlertIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M12 9v4.5M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
    </svg>
  );
}

export function ThumbUpIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M7 22V11M2 13v7a2 2 0 0 0 2 2h12.7a2 2 0 0 0 2-1.6l1.2-6.4a2 2 0 0 0-2-2.4H14V4a2 2 0 0 0-2-2l-3 7H2Z" />
    </svg>
  );
}

export function ThumbDownIcon(props: P) {
  return (
    <svg {...base} {...props}>
      <path d="M17 2v11M22 11V4a2 2 0 0 0-2-2H7.3a2 2 0 0 0-2 1.6L4.1 10a2 2 0 0 0 2 2.4H10v6a2 2 0 0 0 2 2l3-7h7Z" />
    </svg>
  );
}
