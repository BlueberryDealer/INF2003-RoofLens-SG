import { useCallback, useEffect, useState } from 'react';
import { OUTAGE_EVENT } from '../services/api';

// Tells people when part of RoofLens is unavailable, and which part.
// Reads /api/health (one check per database). It checks on load and whenever a
// request fails with 503 or a network error; while something is down it re-checks
// every 10 s, and the banner disappears by itself once both databases answer.
const RECHECK_MS = 10000;

export default function StatusBanner() {
  const [health, setHealth] = useState({ status: 'ok' });

  const check = useCallback(async () => {
    try {
      const res = await fetch('/api/health');
      setHealth(await res.json());
    } catch {
      setHealth({ status: 'unreachable' });
    }
  }, []);

  useEffect(() => {
    check();
    window.addEventListener(OUTAGE_EVENT, check);
    return () => window.removeEventListener(OUTAGE_EVENT, check);
  }, [check]);

  useEffect(() => {
    if (health.status === 'ok') return undefined;
    const t = setInterval(check, RECHECK_MS);
    return () => clearInterval(t);
  }, [health.status, check]);

  if (health.status === 'ok') return null;
  let text;
  if (health.status === 'unreachable') {
    text = 'Can’t reach the RoofLens server. Retrying…';
  } else if (health.status === 'down') {
    text = 'RoofLens can’t reach its databases right now. Retrying…';
  } else {
    const list = health.affected?.length ? health.affected.join(', ') : 'some features';
    text = `Temporarily unavailable: ${list}. Everything else works as usual.`;
  }
  return (
    <div className="status-banner" role="status" aria-live="polite">
      <span>{text}</span>
      <button type="button" className="link" onClick={check}>Check again</button>
    </div>
  );
}
