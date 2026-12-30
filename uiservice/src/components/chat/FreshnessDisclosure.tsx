import type { Provenance } from '../../types/chat.types';

interface Props {
  provenance: Provenance;
}

function formatSync(iso: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;

  const date = d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' });
  const time = d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: false });
  return `${date} ${time}`;
}

/**
 * Provenance strip. Every agent answer states which system the data
 * came from and when it last synced. HR data refreshes once daily,
 * so a confident-looking answer without a timestamp is a trust risk.
 */
export default function FreshnessDisclosure({ provenance }: Props) {
  const stale = provenance.stale === true;
  const synced = formatSync(provenance.syncedAt);

  return (
    <p className={`provenance${stale ? ' provenance--stale' : ''}`}>
      <span className="provenance__dot" aria-hidden="true" />
      <span>{provenance.source}</span>
      {synced && (
        <>
          <span className="provenance__sep" aria-hidden="true">/</span>
          <span>synced {synced}</span>
        </>
      )}
      {stale && <span className="provenance__flag">may be out of date</span>}
    </p>
  );
}
