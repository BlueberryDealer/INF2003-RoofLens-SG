// Small shared pieces used across pages.

export const money = (v) =>
  v === null || v === undefined ? '–' : `$${Math.round(Number(v)).toLocaleString('en-SG')}`;

// "No maximum" is sent as a very high ceiling, since the ranking needs a number.
export const NO_MAX = 20000000;

// 450000 -> "$450k", 1200000 -> "$1.2M": for labels that must stay short.
export const shortMoney = (v) =>
  v >= 1000000 ? `$${(v / 1000000).toFixed(v % 1000000 ? 1 : 0)}M` : `$${Math.round(v / 1000)}k`;

// A price range as a buyer would say it.
export const priceRange = (min = 0, max = NO_MAX) => {
  const lo = Number(min) || 0;
  const hi = Number(max) || NO_MAX;
  if (!lo && hi >= NO_MAX) return 'Any price';
  if (!lo) return `Up to ${shortMoney(hi)}`;
  if (hi >= NO_MAX) return `From ${shortMoney(lo)}`;
  return `${shortMoney(lo)} – ${shortMoney(hi)}`;
};

// "BEDOK NTH RD" -> "Bedok Nth Rd"
export const title = (s) => (s || '').toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());

// Charts draw SVG, whose attributes can't read CSS variables: same values as styles.css.
export const CHART = { ink: '#3b5bdb', grid: '#e3e8f0', muted: '#5b6785' };

// "4 ROOM" -> "4-room", "MULTI GENERATION" -> "Multi-generation", as HDB writes them
export const flatLabel = (t) => {
  const s = (t || '').toLowerCase().replace(' ', '-');
  return /^\d/.test(s) ? s : s.charAt(0).toUpperCase() + s.slice(1);
};

// Flat type for display, where "" / "ALL" / null mean every flat type.
export const typeLabel = (t) => (!t || String(t).toUpperCase() === 'ALL' ? 'All flat types' : flatLabel(t));

// One result row is a building AND a flat type (with "All flat types" a building can appear twice).
export const rowKey = (r) => `${r.block_id}-${r.flat_type}`;

export const metres = (v) =>
  v === null || v === undefined ? '–' : v >= 1000 ? `${(v / 1000).toFixed(1)} km` : `${Math.round(v)} m`;

// The painted block number, as on the side of an HDB block.
export function BlockPlate({ number, size = 'md' }) {
  return (
    <span className={`plate plate-${size}`} aria-label={`Block ${number}`}>
      <small aria-hidden="true">Blk</small>
      <span>{number}</span>
    </span>
  );
}

// key in `scores`, label shown, the name rank_blocks() uses in strengths/weakness/missing
export const FACTORS = [
  ['affordability', 'Price vs similar flats', 'price vs comparable flats'],
  ['mrt', 'MRT', 'MRT access'],
  ['schools', 'Primary schools', 'schools nearby'],
  ['food', 'Hawker food', 'hawker food nearby'],
  ['green', 'Parks', 'green space'],
  ['lease', 'Lease left', 'remaining lease'],
  ['supermarket', 'Supermarket', 'supermarket nearby'],
  ['clinic', 'Clinic', 'clinics nearby'],
  ['preschool', 'Pre-schools', 'pre-schools nearby'],
  ['commute', 'Commute', 'commute'],
];
export const FACTOR_LABEL = Object.fromEntries(FACTORS.map(([, label, db]) => [db, label]));
// Commute is scored only when the buyer picks a workplace, so its bar is shown only then.
const WITHOUT_COMMUTE = FACTORS.filter(([key]) => key !== 'commute');

// Factor -> the amenity type in gold.block_amenity_nearest (distances_m of a result).
const AMENITY_OF = { mrt: 'mrt', schools: 'school', food: 'hawker', green: 'park',
  supermarket: 'supermarket', clinic: 'clinic', preschool: 'preschool' };

// The measured value behind a score, so "0" reads as "the farthest of these results",
// not "none nearby": "340 m", "62 years", "3.6% below", "25 min".
function factValue(key, r) {
  if (key in AMENITY_OF) return metres(r.distances_m?.[AMENITY_OF[key]]);
  if (key === 'lease') return r.remaining_lease == null ? '–' : `${r.remaining_lease} years`;
  if (key === 'commute') return r.commute_min == null ? '–' : `${r.commute_min} min`;
  if (key === 'affordability') {
    const p = r.premium_pct;
    if (p == null) return '–';
    return Math.abs(p) < 0.05 ? 'in line' : `${Math.abs(p).toFixed(1)}% ${p < 0 ? 'below' : 'above'}`;
  }
  return '';
}

// One thin bar per factor, with the value it was scored on; missing data is shown hatched.
// Scores are percent ranks among the results of this search: 100 = best of them, 0 = worst.
export function ScoreBars({ r, count, commute = false }) {
  const gaps = new Set(r.missing || []);
  const shown = commute ? FACTORS : WITHOUT_COMMUTE;
  return (
    <>
      <dl className="scores">
        {shown.map(([key, label, db]) => {
          const gap = gaps.has(db);
          const v = r.scores?.[key];
          return (
            <div key={key} className={gap ? 'score missing' : 'score'}>
              <dt>{label}</dt>
              <dd>
                <span className="bar"><span style={{ width: `${gap ? 100 : v ?? 0}%` }} /></span>
                <span className="num">{gap ? '–' : Math.round(v)}</span>
                <span className="fact">{gap ? 'no data' : factValue(key, r)}</span>
              </dd>
            </div>
          );
        })}
      </dl>
      <p className="hint score-note">
        Each score compares this building with the other {count > 1 ? count - 1 : ''} result{count === 2 ? '' : 's'} of
        your search: 100 is the best of them, 0 the worst{count <= 3 ? ', so with this few results a score is often 0 or 100' : ''}.
      </p>
    </>
  );
}

export function Problem({ error, children }) {
  if (!error && !children) return null;
  return <p className="problem" role="alert">{children || error}</p>;
}
