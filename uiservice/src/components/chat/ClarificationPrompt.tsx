interface Props {
  question: string;
  options?: string[];
  onSelect: (value: string) => void;
  disabled?: boolean;
}

/**
 * Shown when the agent cannot answer without more detail — for
 * example when a name matches more than one employee.
 */
export default function ClarificationPrompt({ question, options, onSelect, disabled }: Props) {
  return (
    <div className="clarify">
      <p className="eyebrow">Needs more detail</p>
      <p className="clarify__question">{question}</p>

      {options && options.length > 0 && (
        <ul className="clarify__options">
          {options.map((option) => (
            <li key={option}>
              <button
                type="button"
                className="chip"
                disabled={disabled}
                onClick={() => onSelect(option)}
              >
                {option}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
