import { isValidElement, useState, type ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type {
  ChatMessage,
  ResponseBlock,
  KnownBlock,
  TextBlock,
  TableBlock,
  ListBlock,
  KeyValueBlock,
  MetricBlock,
} from '../../types/chat.types';
import FreshnessDisclosure from './FreshnessDisclosure';
import ErrorState from './ErrorState';
import ClarificationPrompt from './ClarificationPrompt';
import { CheckIcon, CopyIcon, SparkIcon, ThumbDownIcon, ThumbUpIcon } from '../common/icons';

/**
 * Fenced code block with a language label and a copy control, so a
 * snippet in an answer reads like developer tooling rather than an
 * undifferentiated grey box. Presentation only — the markdown itself
 * is untouched.
 */
function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);

  /* react-markdown hands `pre` a single `code` child carrying the
     language class and the raw source. */
  const codeEl = isValidElement<{ className?: string; children?: ReactNode }>(children)
    ? children
    : null;
  const className = codeEl?.props?.className ?? '';
  const language = /language-([\w+-]+)/.exec(className)?.[1] ?? 'code';
  const source = typeof codeEl?.props?.children === 'string' ? codeEl.props.children : '';

  function copy() {
    if (!source) return;
    void navigator.clipboard?.writeText(source).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    });
  }

  return (
    <div className="codeblock">
      <div className="codeblock__bar">
        <span className="codeblock__lang">{language}</span>
        {source && (
          <button
            type="button"
            className="codeblock__copy"
            onClick={copy}
            title={copied ? 'Copied' : 'Copy code'}
            aria-label={copied ? 'Copied' : 'Copy code'}
          >
            {copied ? <CheckIcon /> : <CopyIcon />}
            <span>{copied ? 'Copied' : 'Copy'}</span>
          </button>
        )}
      </div>
      <pre>{children}</pre>
    </div>
  );
}

/**
 * The tool-calling agent answers in plain markdown (bold, tables, lists) --
 * it has no notion of the structured TableBlock/ListBlock/etc. shapes below,
 * it just writes prose the way a person would. Every such answer arrives as
 * a single `text` block, so that's the one case that needs real markdown
 * rendering rather than a literal `<p>{content}</p>` dump -- confirmed via
 * live testing 2026-08-27 that a markdown table ("| Employee ID | Name |
 * ...") was showing up as raw, unrendered pipe-and-dash text. remark-gfm
 * specifically for GFM tables -- CommonMark alone doesn't support them.
 * table/th/td map onto the SAME .data-table/.block-table-wrap classes the
 * real TableBlock case below already uses, so a markdown table and a
 * structured TableBlock look identical either way.
 */
function MarkdownText({ content }: { content: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        table: ({ children }) => (
          <div className="block-table-wrap">
            <table className="data-table data-table--markdown">{children}</table>
          </div>
        ),
        p: ({ children }) => <p className="block-text">{children}</p>,
        ul: ({ children }) => <ul className="block-list">{children}</ul>,
        ol: ({ children }) => <ol className="block-list block-list--ordered">{children}</ol>,
        pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
        a: ({ href, children }) => (
          <a href={href} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        ),
      }}
    >
      {content}
    </ReactMarkdown>
  );
}

interface Props {
  message: ChatMessage;
  agentName?: string;
  onRetry?: () => void;
  onRate?: (id: string, rating: 'helpful' | 'not_helpful') => void;
  onClarify?: (value: string) => void;
  busy?: boolean;
}

/**
 * Narrows an unmodelled block to one of the known shapes.
 * The agent's response contract is not finalised, so anything
 * unrecognised must still render something rather than nothing.
 */
function asKnown(block: ResponseBlock): KnownBlock | null {
  switch (block.type) {
    case 'text':
      return typeof (block as TextBlock).content === 'string' ? (block as TextBlock) : null;
    case 'table':
      return Array.isArray((block as TableBlock).columns) &&
             Array.isArray((block as TableBlock).rows)
        ? (block as TableBlock) : null;
    case 'list':
      return Array.isArray((block as ListBlock).items) ? (block as ListBlock) : null;
    case 'keyvalue':
      return Array.isArray((block as KeyValueBlock).pairs) ? (block as KeyValueBlock) : null;
    case 'metric':
      return Array.isArray((block as MetricBlock).metrics) ? (block as MetricBlock) : null;
    default:
      return null;
  }
}

/** Last resort: show the payload rather than an empty bubble. */
function FallbackBlock({ block }: { block: ResponseBlock }) {
  const raw = block as unknown as Record<string, unknown>;
  const text =
    typeof raw.content === 'string' ? raw.content
    : typeof raw.text === 'string' ? raw.text
    : typeof raw.message === 'string' ? raw.message
    : JSON.stringify(block, null, 2);

  return (
    <div className="block-fallback">
      <p className="eyebrow">Unrecognised block: {String(block.type)}</p>
      <pre className="block-fallback__pre">{text}</pre>
    </div>
  );
}

function BlockView({ block }: { block: ResponseBlock }) {
  const known = asKnown(block);
  if (!known) return <FallbackBlock block={block} />;

  switch (known.type) {
    case 'text':
      return <MarkdownText content={known.content} />;

    case 'table':
      return (
        <div className="block-table-wrap">
          {known.caption && <p className="eyebrow">{known.caption}</p>}
          <table className="data-table">
            <thead>
              <tr>
                {known.columns.map((c) => (
                  <th key={c} scope="col">{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {known.rows.map((row, i) => (
                <tr key={i}>
                  {row.map((cell, j) => (
                    <td key={j}>{cell ?? '—'}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );

    case 'list':
      return (
        <div>
          {known.caption && <p className="eyebrow">{known.caption}</p>}
          <ul className="block-list">
            {known.items.map((item, i) => (
              <li key={i}>{item}</li>
            ))}
          </ul>
        </div>
      );

    case 'keyvalue':
      return (
        <div>
          {known.caption && <p className="eyebrow">{known.caption}</p>}
          <dl className="block-kv">
            {known.pairs.map((pair) => (
              <div key={pair.label} className="block-kv__row">
                <dt>{pair.label}</dt>
                <dd className="data">{pair.value ?? '—'}</dd>
              </div>
            ))}
          </dl>
        </div>
      );

    case 'metric':
      return (
        <ul className="block-metrics">
          {known.metrics.map((m) => (
            <li key={m.label} className="metric">
              <span className="metric__value data">
                {m.value}
                {m.unit && <span className="metric__unit">{m.unit}</span>}
              </span>
              <span className="metric__label">{m.label}</span>
            </li>
          ))}
        </ul>
      );

    default:
      return <FallbackBlock block={block} />;
  }
}

export default function MessageBubble({
  message,
  agentName = 'WorkMate',
  onRetry,
  onRate,
  onClarify,
  busy,
}: Props) {
  if (message.author === 'user') {
    return (
      <li className="msg msg--user">
        <div className="bubble bubble--user">
          <p>{message.text}</p>
        </div>
        {message.status === 'failed' && (
          <span className="msg__status">Not delivered</span>
        )}
      </li>
    );
  }

  return (
    <li className="msg msg--agent">
      <div className="agent-head">
        <span className="agent-head__avatar" aria-hidden="true">
          <SparkIcon />
        </span>
        <span className="agent-head__name">{agentName}</span>
        {message.agentSource && message.agentSource !== 'unknown' && (
          <span className="agent-head__source">· {message.agentSource}</span>
        )}
      </div>

      <div className="bubble bubble--agent">
        {message.error ? (
          <ErrorState error={message.error} onRetry={onRetry} />
        ) : (
          <>
            <div className="bubble__blocks">
              {message.blocks?.map((block, i) => (
                <BlockView key={i} block={block} />
              ))}
            </div>

            {message.clarification && onClarify && (
              <ClarificationPrompt
                question={message.clarification.question}
                options={message.clarification.options}
                onSelect={onClarify}
                disabled={busy}
              />
            )}

            {message.provenance && <FreshnessDisclosure provenance={message.provenance} />}

            {onRate && (
              <div className="feedback">
                <span className="feedback__label">Was this useful?</span>
                <button
                  type="button"
                  className={`feedback__btn${message.feedback === 'helpful' ? ' is-active' : ''}`}
                  aria-pressed={message.feedback === 'helpful'}
                  onClick={() => onRate(message.id, 'helpful')}
                >
                  <ThumbUpIcon />
                  Yes
                </button>
                <button
                  type="button"
                  className={`feedback__btn${message.feedback === 'not_helpful' ? ' is-active' : ''}`}
                  aria-pressed={message.feedback === 'not_helpful'}
                  onClick={() => onRate(message.id, 'not_helpful')}
                >
                  <ThumbDownIcon />
                  No
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </li>
  );
}
