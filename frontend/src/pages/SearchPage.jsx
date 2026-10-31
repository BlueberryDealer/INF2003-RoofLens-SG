import { useEffect, useMemo, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import FilterDropdown from '../components/FilterDropdown';
import ResultsMap from '../components/ResultsMap';
import { BlockArt, Skyline } from '../components/art';
import { FACTOR_LABEL, NO_MAX, Problem, ScoreBars, flatLabel, metres, money, priceRange, rowKey, title, typeLabel } from '../components/ui';
import { useApi } from '../hooks/useApi';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';

// Price steps for the range picker, as on property portals.
const MIN_PRICES = [0, 200000, 300000, 400000, 500000, 600000, 700000, 800000, 900000, 1000000, 1200000];
const MAX_PRICES = [300000, 400000, 500000, 600000, 700000, 800000, 900000, 1000000, 1200000, 1500000, NO_MAX];
const LEASES = [0, 50, 60, 70, 80, 90];

// What a buyer can prioritise. Ticked factors count 3 times as much as the rest.
const PRIORITIES = [
  ['w_affordability', 'Good value for money'],
  ['w_mrt', 'Near an MRT station'],
  ['w_schools', 'Near primary schools'],
  ['w_food', 'Near hawker food'],
  ['w_green', 'Near parks'],
  ['w_lease', 'More lease left'],
  ['w_supermarket', 'Near a supermarket'],
  ['w_clinic', 'Near a clinic'],
  ['w_preschool', 'Near pre-schools'],
];
const SHORT = { w_affordability: 'value', w_mrt: 'MRT', w_schools: 'schools', w_food: 'hawker food', w_green: 'parks', w_lease: 'lease',
  w_supermarket: 'supermarket', w_clinic: 'clinic', w_preschool: 'pre-schools' };
// "Clear all" returns here: every filter open. flat_type '' = all flat types; hub_id '' = no workplace.
// "More filters" (floors, area, school, for sale) default to off.
const MORE = { floors: [], area_min: '', area_max: '', school: '', school_km: 1, for_sale: false };
const DEFAULTS = { flat_type: '', budget_min: 0, budget_max: NO_MAX, min_lease: 0, towns: [], priorities: [], hub_id: '', ...MORE };
// HDB's floor bands; the API numbers them 1-7.
const FLOOR_BANDS = ['1st - 5th floor', '6th - 10th floor', '11th - 15th floor', '16th - 20th floor',
  '21st - 25th floor', '26th - 30th floor', 'Above 30th floor'];
const AREAS = [40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 150];

// Search criteria live in the URL, so saved searches and shared links reopen the same results.
function fromUrl(sp) {
  return {
    flat_type: (sp.get('flat_type') || '').toUpperCase() === 'ALL' ? '' : sp.get('flat_type') || '',
    budget_min: Number(sp.get('budget_min') || 0),
    budget_max: Number(sp.get('budget_max') || NO_MAX),
    min_lease: Number(sp.get('min_lease') || 0),
    towns: sp.get('towns') ? sp.get('towns').split(',') : [],
    priorities: PRIORITIES.map(([k]) => k).filter((k) => Number(sp.get(k) || 1) >= 3),
    hub_id: sp.get('hub_id') || '',
    floors: sp.get('floors') ? sp.get('floors').split(',').map(Number) : [],
    area_min: sp.get('area_min') ? Number(sp.get('area_min')) : '',
    area_max: sp.get('area_max') ? Number(sp.get('area_max')) : '',
    school: sp.get('school') || '',
    school_km: Number(sp.get('school_km') || 1),
    for_sale: sp.get('for_sale') === 'true',
  };
}

// JevAI's answer (the same parameters /search/rank takes) -> the form's state.
function fromParams(p) {
  return {
    flat_type: p.flat_type || '',
    budget_min: Number(p.budget_min) || 0,
    budget_max: Number(p.budget_max) || NO_MAX,
    min_lease: Number(p.min_lease) || 0,
    towns: p.towns || [],
    priorities: PRIORITIES.map(([k]) => k).filter((k) => Number(p[k]) >= 3),
    hub_id: p.hub_id ? String(p.hub_id) : '',
    floors: p.floor_bands || [],
    area_min: p.area_min ? Number(p.area_min) : '',
    area_max: p.area_max ? Number(p.area_max) : '',
    school: p.school || '',
    school_km: p.school_m >= 2000 ? 2 : 1,
    for_sale: !!p.for_sale,
  };
}

function toQuery(c) {
  const q = { budget_max: c.budget_max, min_lease: c.min_lease };
  if (c.flat_type) q.flat_type = c.flat_type;
  if (c.budget_min) q.budget_min = c.budget_min;
  if (c.towns.length) q.towns = c.towns.join(',');
  PRIORITIES.forEach(([k]) => { q[k] = c.priorities.includes(k) ? 3 : 1; });
  // Choosing a workplace makes commute a priority (weight 3, like a ticked item);
  // without one the factor is off.
  if (c.hub_id) { q.hub_id = c.hub_id; q.w_commute = 3; } else { q.w_commute = 0; }
  if (c.floors?.length) q.floors = [...c.floors].sort((a, b) => a - b).join(',');
  if (c.area_min) q.area_min = c.area_min;
  if (c.area_max) q.area_max = c.area_max;
  if (c.school) { q.school = c.school; q.school_km = c.school_km || 1; }
  if (c.for_sale) q.for_sale = 'true';
  return q;
}

// How many of the "More filters" are switched on (shown on the button).
const moreCount = (c) => [c.floors?.length, c.area_min || c.area_max, c.school, c.for_sale].filter(Boolean).length;

export default function SearchPage() {
  const [sp, setSp] = useSearchParams();
  const applied = useMemo(() => fromUrl(sp), [sp]);
  const [form, setForm] = useState(applied);
  useEffect(() => { setForm(applied); }, [applied]);

  const towns = useApi('/api/towns');
  const flatTypes = useApi('/api/flat-types');
  const hubs = useApi('/api/hubs');
  const hubName = (id) => (hubs.data || []).find((h) => String(h.hub_id) === String(id))?.name;
  const schools = useApi('/api/schools');
  // Schools are referred to by school_key, which stays the same when the data is reloaded.
  const schoolName = (key) => title((schools.data || []).find((x) => x.school_key === key)?.name || '');
  const query = useMemo(() => toQuery(applied), [applied]);
  // A JevAI answer already holds the ranked results for its filters: show those
  // instead of asking again (which would also log the search twice). Changing any
  // filter makes the key differ, and the form's own search takes over.
  const [nl, setNl] = useState(null);
  const fromNl = nl !== null && nl.key === JSON.stringify(query);
  const formResults = useApi(fromNl ? null : '/api/search/rank', { ...query, limit: 30 });
  const results = fromNl ? { data: nl.data, loading: false, error: null } : formResults;
  const askJevai = (data) => {
    const c = fromParams(data.params);
    setNl({ key: JSON.stringify(toQuery(c)), data });
    setForm(c);
    setSp(toQuery(c));
  };

  const [sort, setSort] = useState('match');
  const [active, setActive] = useState(null);
  const sorted = useMemo(() => {
    const rows = [...(results.data?.results || [])];
    if (sort === 'price') rows.sort((a, b) => a.median_price - b.median_price);
    if (sort === 'lease') rows.sort((a, b) => b.remaining_lease - a.remaining_lease);
    return rows;
  }, [results.data, sort]);

  const update = (patch) => setForm((f) => ({ ...f, ...patch }));
  const toggle = (key, value) => setForm((f) => ({
    ...f, [key]: f[key].includes(value) ? f[key].filter((v) => v !== value) : [...f[key], value] }));
  const search = (e) => { e.preventDefault(); setSp(toQuery(form)); };
  const clear = () => { setForm(DEFAULTS); setSp({}); };   // a bare URL means the defaults
  const same = (a, b) => JSON.stringify(toQuery(a)) === JSON.stringify(toQuery(b));
  const isDefault = same(form, DEFAULTS) && same(applied, DEFAULTS);

  const townSummary = form.towns.length === 0 ? 'All towns'
    : form.towns.length === 1 ? title(form.towns[0]) : `${form.towns.length} towns`;
  const prioritySummary = form.priorities.length === 0 ? 'No preference'
    : form.priorities.length <= 2 ? form.priorities.map((k) => SHORT[k]).join(', ').replace(/^./, (c) => c.toUpperCase())
      : `${form.priorities.length} chosen`;

  return (
    <div className="search-page">
      <section className="hero">
        <div className="hero-text">
          <h1>Find a resale flat that fits your life</h1>
          <p>Compare HDB blocks on price, location and lease, ranked on what matters to you.</p>
        </div>
        <Skyline />
      </section>
      <JevaiBox onAnswer={askJevai} answer={fromNl ? nl.data : null} />
      <form className="filter-bar" onSubmit={search} aria-label="Search for resale flats">
        <FilterDropdown label="Location" summary={townSummary} wide>
          <div className="panel-actions">
            <button type="button" className="link" onClick={() => update({ towns: (towns.data || []).map((t) => t.town_name) })}>Select all</button>
            <button type="button" className="link" onClick={() => update({ towns: [] })}>Clear</button>
          </div>
          <div className="check-grid">
            {(towns.data || []).map((t) => (
              <label key={t.town_name} className="check">
                <input type="checkbox" checked={form.towns.includes(t.town_name)} onChange={() => toggle('towns', t.town_name)} />
                {title(t.town_name)}
              </label>
            ))}
          </div>
        </FilterDropdown>

        <FilterDropdown label="Price" summary={priceRange(form.budget_min, form.budget_max)}>
          <div className="price-range">
            <div className="option-list" role="listbox" aria-label="Minimum price">
              <span className="option-head">Minimum</span>
              {MIN_PRICES.map((p) => (
                <button key={p} type="button" role="option" aria-selected={form.budget_min === p}
                        className={form.budget_min === p ? 'on' : ''} disabled={p >= form.budget_max}
                        onClick={() => update({ budget_min: p })}>
                  {p ? money(p) : 'No minimum'}
                </button>
              ))}
            </div>
            <div className="option-list" role="listbox" aria-label="Maximum price">
              <span className="option-head">Maximum</span>
              {MAX_PRICES.map((p) => (
                <button key={p} type="button" role="option" aria-selected={form.budget_max === p}
                        className={form.budget_max === p ? 'on' : ''} disabled={p <= form.budget_min}
                        onClick={() => update({ budget_max: p })}>
                  {p >= NO_MAX ? 'No maximum' : money(p)}
                </button>
              ))}
            </div>
          </div>
          <p className="panel-hint">Based on each building’s median price for the flat type you choose.</p>
        </FilterDropdown>

        <FilterDropdown label="Flat type" summary={typeLabel(form.flat_type)}>
          {(close) => (
            <div className="option-list" role="listbox" aria-label="Flat type">
              <button type="button" role="option" aria-selected={!form.flat_type}
                      className={!form.flat_type ? 'on' : ''} onClick={() => { update({ flat_type: '' }); close(); }}>
                All flat types
              </button>
              {(flatTypes.data || []).map((f) => (
                <button key={f.name} type="button" role="option" aria-selected={form.flat_type === f.name}
                        className={form.flat_type === f.name ? 'on' : ''} onClick={() => { update({ flat_type: f.name }); close(); }}>
                  {flatLabel(f.name)}
                </button>
              ))}
            </div>
          )}
        </FilterDropdown>

        <FilterDropdown label="Lease left" summary={form.min_lease ? `${form.min_lease}+ years` : 'Any'}>
          {(close) => (
            <div className="option-list" role="listbox" aria-label="Minimum lease left">
              {LEASES.map((y) => (
                <button key={y} type="button" role="option" aria-selected={form.min_lease === y}
                        className={form.min_lease === y ? 'on' : ''} onClick={() => { update({ min_lease: y }); close(); }}>
                  {y ? `At least ${y} years` : 'Any'}
                </button>
              ))}
            </div>
          )}
        </FilterDropdown>

        <FilterDropdown label="Commute to" summary={form.hub_id ? hubName(form.hub_id) || 'Workplace' : 'Anywhere'}>
          {(close) => (
            <>
              <div className="option-list" role="listbox" aria-label="Workplace">
                <button type="button" role="option" aria-selected={!form.hub_id}
                        className={!form.hub_id ? 'on' : ''} onClick={() => { update({ hub_id: '' }); close(); }}>
                  No workplace
                </button>
                {(hubs.data || []).map((h) => (
                  <button key={h.hub_id} type="button" role="option" aria-selected={String(form.hub_id) === String(h.hub_id)}
                          className={String(form.hub_id) === String(h.hub_id) ? 'on' : ''}
                          onClick={() => { update({ hub_id: String(h.hub_id) }); close(); }}>
                    {h.name}
                  </button>
                ))}
              </div>
              <p className="panel-hint">Blocks with a shorter trip there rank higher. Times are estimates for a typical MRT journey.</p>
            </>
          )}
        </FilterDropdown>

        <FilterDropdown label="What matters most" summary={prioritySummary}>
          <p className="panel-hint">Tick what matters most. Ticked items count three times as much in the ranking.</p>
          {PRIORITIES.map(([k, label]) => (
            <label key={k} className="check">
              <input type="checkbox" checked={form.priorities.includes(k)} onChange={() => toggle('priorities', k)} />
              {label}
            </label>
          ))}
        </FilterDropdown>

        <MoreFilters form={form} update={update} schools={schools.data || []} schoolName={schoolName}
                     onApply={(c) => setSp(toQuery(c))} applied={applied} />

        <div className="filter-actions">
          <button className="primary" type="submit">Search</button>
          <button type="button" className="link" onClick={clear} disabled={isDefault}>Clear all</button>
        </div>
      </form>
      <SearchProfiles form={form} onLoad={(c) => { setForm(c); setSp(toQuery(c)); }} />

      <div className="results-split">
        <section className="results-list" aria-live="polite">
          <header className="results-head">
            <h2>Search results {results.data && <small>({results.data.count} buildings)</small>}</h2>
            <div className="results-tools">
              <label className="inline-label">Sort by
                <select value={sort} onChange={(e) => setSort(e.target.value)}>
                  <option value="match">Best match</option>
                  <option value="price">Lowest price</option>
                  <option value="lease">Most lease left</option>
                </select>
              </label>
            </div>
            <p className="note">Match score compares each building with the others in your results on what matters to you. 50 is average.</p>
          </header>

          <Problem error={results.error && friendly(results.error)} />
          {results.loading && !results.data && <p className="hint">Finding buildings…</p>}
          {results.data?.count === 0 && (
            <p className="hint">No buildings match all your filters. Try a higher price, more towns or a shorter lease.</p>
          )}
          <ol className="ranked">
            {sorted.map((r) => (
              <ResultCard key={rowKey(r)} r={r} count={results.data.count} hub={hubName(applied.hub_id)} school={applied.school && schoolName(applied.school)}
                          active={active === rowKey(r)} onHover={setActive} />
            ))}
          </ol>
        </section>

        <aside className="results-map-wrap" aria-label="Map of results">
          <ResultsMap results={results.data?.results || []} active={active} onHover={setActive} />
        </aside>
      </div>
    </div>
  );
}

// "More filters", as on HDB's Find a Flat page. Changes stay in the form until
// "Apply filters" (which also searches); "Clear" switches all of them off.
function MoreFilters({ form, update, schools, schoolName, onApply, applied }) {
  const [q, setQ] = useState('');
  const n = moreCount(form);
  const toggleFloor = (b) => update({ floors: form.floors.includes(b) ? form.floors.filter((x) => x !== b) : [...form.floors, b] });
  const matches = q.trim().length < 2 ? [] : schools.filter((x) => x.name.toLowerCase().includes(q.trim().toLowerCase())).slice(0, 8);
  return (
    <FilterDropdown label="More filters" summary={n ? `${n} on` : 'None'} wide align="right">
      {(close) => (
        <div className="more-filters">
          <fieldset>
            <legend>Floor range</legend>
            <div className="panel-actions">
              <button type="button" className="link" onClick={() => update({ floors: [1, 2, 3, 4, 5, 6, 7] })}>Select all</button>
              <button type="button" className="link" onClick={() => update({ floors: [] })}>Clear</button>
            </div>
            {FLOOR_BANDS.map((label, i) => (
              <label key={label} className="check">
                <input type="checkbox" checked={form.floors.includes(i + 1)} onChange={() => toggleFloor(i + 1)} /> {label}
              </label>
            ))}
            <p className="panel-hint">Blocks where flats on these floors sold in the last 2 years.</p>
          </fieldset>

          <div className="more-col">
            <fieldset>
              <legend>Floor area</legend>
              <div className="area-range">
                <label className="field"><span>Minimum</span>
                  <select value={form.area_min} onChange={(e) => update({ area_min: e.target.value ? Number(e.target.value) : '' })}>
                    <option value="">Any</option>
                    {AREAS.filter((a) => !form.area_max || a <= form.area_max).map((a) => <option key={a} value={a}>{a} sqm</option>)}
                  </select></label>
                <label className="field"><span>Maximum</span>
                  <select value={form.area_max} onChange={(e) => update({ area_max: e.target.value ? Number(e.target.value) : '' })}>
                    <option value="">Any</option>
                    {AREAS.filter((a) => !form.area_min || a >= form.area_min).map((a) => <option key={a} value={a}>{a} sqm</option>)}
                  </select></label>
              </div>
            </fieldset>

            <fieldset>
              <legend>Availability</legend>
              <label className="check">
                <input type="checkbox" checked={form.for_sale} onChange={() => update({ for_sale: !form.for_sale })} />
                Only flats for sale now
              </label>
            </fieldset>
            <fieldset className="span2">
              <legend>Near a primary school</legend>
              {form.school ? (
                <div className="chosen">
                  <strong>{schoolName(form.school)}</strong>
                  <button type="button" className="link" onClick={() => update({ school: '' })}>Change</button>
                </div>
              ) : (
                <>
                  <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Type a school name, e.g. Nanyang"
                         aria-label="Search primary schools" />
                  {matches.length > 0 && (
                    <ul className="option-list school-list" role="listbox" aria-label="Primary schools">
                      {matches.map((x) => (
                        <li key={x.school_key}>
                          <button type="button" role="option" aria-selected="false"
                                  onClick={() => { update({ school: x.school_key }); setQ(''); }}>{title(x.name)}</button>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
              <div className="radio-row" role="radiogroup" aria-label="Distance">
                {[1, 2].map((km) => (
                  <label key={km} className="check">
                    <input type="radio" name="school_km" checked={form.school_km === km} onChange={() => update({ school_km: km })} />
                    Within {km} km
                  </label>
                ))}
              </div>
              <p className="panel-hint">Distances used for Primary 1 registration priority (straight line from the block).</p>
            </fieldset>

          </div>

          <div className="more-actions">
            <button type="button" className="link" disabled={!n}
                    onClick={() => update({ ...MORE })}>Clear</button>
            <button type="button" onClick={() => { update({ floors: applied.floors, area_min: applied.area_min, area_max: applied.area_max,
              school: applied.school, school_km: applied.school_km, for_sale: applied.for_sale }); close(); }}>Cancel</button>
            <button type="button" className="primary" onClick={() => { onApply(form); close(); }}>Apply filters</button>
          </div>
        </div>
      )}
    </FilterDropdown>
  );
}

// JevAI: type what you want; the AI fills in the filters below, the database ranks.
function JevaiBox({ onAnswer, answer }) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const ask = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const { data } = await api('/api/search/nl', { method: 'POST', body: { query: text.trim(), limit: 30 } });
      onAnswer(data);
    } catch (err) { setError(friendly(err)); }
    setBusy(false);
  };
  return (
    <section className="jevai" aria-label="Ask JevAI">
      <form className="jevai-form" onSubmit={ask}>
        <label htmlFor="jevai-input" className="jevai-label">Ask JevAI</label>
        <input id="jevai-input" value={text} onChange={(e) => setText(e.target.value)} minLength={3} maxLength={300} required
               placeholder="e.g. 4-room under $600k in Tampines or Bedok, near MRT, I work at one-north" />
        <button type="submit" className="primary" disabled={busy || text.trim().length < 3}>{busy ? 'Reading…' : 'Ask'}</button>
      </form>
      <Problem error={error} />
      {answer && (
        <p className="jevai-answer" role="status">
          <strong>JevAI understood:</strong> {answer.understood}{' '}
          <span className="note">
            {answer.interpreted_by === 'jev' ? 'Read by Jev.' : 'Read by keyword rules (Jev not connected).'} The
            filters below are set to match; change any of them to adjust.
          </span>
        </p>
      )}
    </section>
  );
}

// "MRT access" -> "MRT", "schools nearby" -> "primary schools"
const phrase = (f) => { const l = FACTOR_LABEL[f] || f; return l === 'MRT' ? l : l.toLowerCase(); };

function ResultCard({ r, count, hub, school, active, onHover }) {
  const [blockNo, ...street] = r.address.split(' ');
  const premium = r.premium_pct;
  return (
    <li className={active ? 'result active' : 'result'} onMouseEnter={() => onHover(rowKey(r))} onMouseLeave={() => onHover(null)}>
      <Link to={`/blocks/${r.block_id}?flat_type=${encodeURIComponent(r.flat_type)}`} className="result-link">
        <figure className="result-art">
          <BlockArt number={blockNo} storeys={r.max_storey} seed={r.block_id} />
          <span className="rank" aria-label={`Number ${r.rank} on the map`}>{r.rank}</span>
        </figure>
        <div className="result-main">
          <h3>Blk {blockNo} {title(street.join(' '))}</h3>
          <p className="town">{title(r.town)}{r.postal_code && <> S({r.postal_code})</>}</p>
          <p className="price"><strong>{money(r.median_price)}</strong> <span>median {flatLabel(r.flat_type)} price</span></p>
          <p className="facts">
            {premium !== null && premium !== undefined && (Math.abs(premium) < 0.05
              ? <span className="tag">In line with similar flats</span>
              : (
                <span className={premium < 0 ? 'tag good' : 'tag bad'}>
                  {Math.abs(premium).toFixed(1)}% {premium < 0 ? 'below' : 'above'} similar flats
                </span>
              ))}
            {r.commute_min != null && hub && <span className="tag">About {r.commute_min} min to {hub} by MRT</span>}
            {r.chosen_school_m != null && school && <span className="tag">{metres(r.chosen_school_m)} to {school}</span>}
            {r.for_sale > 0 && <span className="tag good">{r.for_sale} for sale now</span>}
            {r.median_area != null && <span className="tag">{Math.round(r.median_area)} sqm (median)</span>}
            <span className="tag">{r.remaining_lease} years lease left</span>
            <span className="tag">{r.txn_count} sales in 2 years</span>
          </p>
          <p className="why">
            {r.strengths?.length > 0 && <>Strong on {r.strengths.map(phrase).join(' and ')}. </>}
            {r.weakness && <>Weakest on {phrase(r.weakness)}.</>}
          </p>
        </div>
        <div className="result-score">
          <p className="total"><span>Match score</span><strong>{Math.round(r.total_score)}</strong></p>
        </div>
      </Link>
      <details className="breakdown">
        <summary>How this score is made up</summary>
        <ScoreBars r={r} count={count} commute={!!hub} />
      </details>
    </li>
  );
}

// Saved searches ("search profiles"): stored per account in Postgres (app.saved_search,
// protected by row-level security), so they need a login. Logged-out users are
// offered a login that brings them back to the same search afterwards.
function SearchProfiles({ form, onLoad }) {
  const { user } = useAuth();
  const { pathname, search } = useLocation();
  const saved = useApi(user ? '/api/me/searches' : null);
  const [name, setName] = useState('');
  const [msg, setMsg] = useState(null);        // "Saved as ..." under the menus, fades after a few seconds
  const [error, setError] = useState(null);    // shown inside the save form, next to the name
  useEffect(() => { if (!msg) return undefined; const t = setTimeout(() => setMsg(null), 4000); return () => clearTimeout(t); }, [msg]);
  const loginLink = `/account?next=${encodeURIComponent(pathname + search)}`;

  const save = async (e, close) => {
    e.preventDefault();
    setError(null);
    // flat_type is always stored (a CHECK requires it): "ALL" when no type is chosen.
    const params = { ...toQuery(form), flat_type: form.flat_type || 'ALL', towns: form.towns.length ? form.towns : undefined };
    try {
      await api('/api/me/searches', { method: 'POST', body: { name: name.trim(), params } });
      setMsg(`Saved as “${name.trim()}”.`); setName(''); saved.reload();
      onLoad(form);                      // the results now match what was saved
      close();
    } catch (err) { setError(friendly(err)); }
  };

  const needLogin = (what) => (
    <div className="login-prompt">
      <p>Log in to {what}. Your search profiles are kept with your account, so they’re there on any device.</p>
      <Link className="button primary" to={loginLink}>Log in</Link>
      <Link className="button" to={`${loginLink}&mode=register`}>Create an account</Link>
    </div>
  );

  return (
    <div className="profiles">
      <ProfileMenu label="Load search profile" icon="load">
        {(close) => (!user ? needLogin('load your saved searches') : (
          <>
            {saved.loading && !saved.data && <p className="panel-hint">Loading…</p>}
            {saved.data?.length === 0 && <p className="panel-hint">No saved searches yet. Set your filters, then use “Save search profile”.</p>}
            <ul className="profile-list">
              {(saved.data || []).map((s) => (
                <li key={s.search_id}>
                  <button type="button" onClick={() => { onLoad(fromUrl(new URLSearchParams(asQuery(s.params)))); close(); }}>
                    <strong>{s.name}</strong>
                    <span>{typeLabel(s.params.flat_type)}, {priceRange(s.params.budget_min, s.params.budget_max).toLowerCase()}
                      {s.params.towns?.length ? `, ${s.params.towns.length === 1 ? title(s.params.towns[0]) : `${s.params.towns.length} towns`}` : ''}</span>
                  </button>
                </li>
              ))}
            </ul>
            {saved.data?.length > 0 && <Link className="panel-hint" to="/watchlist">Manage saved searches</Link>}
          </>
        ))}
      </ProfileMenu>
      <ProfileMenu label="Save search profile" icon="save">
        {(close) => (!user ? needLogin('save this search') : (
          <form className="stack" onSubmit={(e) => save(e, close)}>
            <label className="field"><span>Name this search</span>
              <input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} required autoFocus
                     placeholder="e.g. Near Mum in Tampines" /></label>
            <Problem error={error} />
            <p className="panel-hint">Saves the filters shown above: {typeLabel(form.flat_type)}, {priceRange(form.budget_min, form.budget_max).toLowerCase()}.</p>
            <button type="submit" className="primary">Save</button>
          </form>
        ))}
      </ProfileMenu>
      {msg && <span className="note" role="status">{msg}</span>}
    </div>
  );
}

// Saved params (towns as a list) -> URL-style params (towns comma-separated).
const asQuery = (params) => Object.fromEntries(Object.entries(params)
  .filter(([, v]) => v !== undefined && v !== null)
  .map(([k, v]) => [k, Array.isArray(v) ? v.join(',') : String(v)]));

function ProfileMenu({ label, icon, children }) {
  return (
    <FilterDropdown summary={<><ProfileIcon name={icon} />{label}</>} plain>
      {children}
    </FilterDropdown>
  );
}

function ProfileIcon({ name }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {name === 'save'
        ? <path d="M6 3h12v18l-6-4-6 4z" />
        : <><path d="M3 7h6l2 2h10v10H3z" /><path d="M12 12v5M9.5 14.5 12 17l2.5-2.5" /></>}
    </svg>
  );
}
