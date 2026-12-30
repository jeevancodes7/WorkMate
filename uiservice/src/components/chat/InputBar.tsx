import { useEffect, useRef, useState } from 'react';
import { SendIcon } from '../common/icons';

interface Props {
  onSend: (text: string) => void;
  disabled?: boolean;
  placeholder?: string;
}

const MAX_LENGTH = 1000;

export default function InputBar({ onSend, disabled, placeholder }: Props) {
  const [value, setValue] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);

  /* Grow with content, up to a cap. */
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [value]);

  function submit() {
    const text = value.trim();
    if (!text || disabled) return;
    onSend(text);
    setValue('');
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  }

  const remaining = MAX_LENGTH - value.length;

  return (
    <div className="composer">
      <div className="composer__inner">
        <div className="composer__field">
          <label htmlFor="prompt" className="sr-only">
            Ask a question about HR
          </label>
          <textarea
            id="prompt"
            ref={ref}
            rows={1}
            value={value}
            maxLength={MAX_LENGTH}
            disabled={disabled}
            placeholder={placeholder ?? 'Ask your agent anything…'}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <button
            type="button"
            className="btn btn--primary btn--send"
            disabled={disabled || !value.trim()}
            onClick={submit}
            title={disabled ? 'Waiting for the agent' : 'Send'}
            aria-label="Send"
          >
            <SendIcon aria-hidden="true" />
          </button>
        </div>

        <div className="composer__meta">
          <span>Enter to send, Shift + Enter for a new line</span>
          {remaining < 100 && <span className="data">{remaining} left</span>}
        </div>
      </div>
    </div>
  );
}
