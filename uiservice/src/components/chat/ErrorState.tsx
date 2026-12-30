import type { ChatError } from '../../types/chat.types';
import { AlertIcon, RetryIcon } from '../common/icons';

interface Props {
  error: ChatError;
  onRetry?: () => void;
}

export default function ErrorState({ error, onRetry }: Props) {
  return (
    <div className="error-state" role="alert">
      <span className="error-state__icon" aria-hidden="true">
        <AlertIcon />
      </span>
      <p className="eyebrow error-state__code">{error.code.replace(/_/g, ' ')}</p>
      <p className="error-state__message">{error.message}</p>
      {error.retryable && onRetry && (
        <button type="button" className="btn btn--ghost btn--sm" onClick={onRetry}>
          <RetryIcon aria-hidden="true" />
          Try again
        </button>
      )}
    </div>
  );
}
