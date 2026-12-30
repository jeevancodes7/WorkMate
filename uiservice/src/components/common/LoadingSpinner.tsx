interface Props {
  label?: string;
  /** 'inline' sits in a message row; 'page' fills the viewport. */
  variant?: 'inline' | 'page';
}

export default function LoadingSpinner({ label, variant = 'inline' }: Props) {
  const isPage = variant === 'page';

  if (!isPage) {
    return (
      <div role="status" aria-live="polite" className="typing">
        <span className="typing__dots" aria-hidden="true">
          <span />
          <span />
          <span />
        </span>
        {label && <span className="typing__label">{label}</span>}
      </div>
    );
  }

  return (
    <div role="status" aria-live="polite" className="page-state">
      <span className="page-state__spinner" aria-hidden="true" />
      {label && <span className="page-state__body">{label}</span>}
    </div>
  );
}
