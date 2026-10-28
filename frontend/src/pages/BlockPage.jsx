import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { CircleMarker, MapContainer, TileLayer, Tooltip } from 'react-leaflet';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip as ChartTip, XAxis, YAxis } from 'recharts';
import { BlockArt, Icon } from '../components/art';
import { CHART, Problem, flatLabel, metres, money, title } from '../components/ui';
import ForSale from '../components/ForSale';
import Reviews from '../components/Reviews';
import { KeepInsideSingapore, ONEMAP_BOUNDS } from '../components/ResultsMap';
import { useApi } from '../hooks/useApi';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';

const AMENITIES = [['mrt', 'MRT'], ['school', 'Schools'], ['hawker', 'Hawker'], ['park', 'Parks'],
  ['supermarket', 'Supermarkets'], ['clinic', 'Clinics'], ['preschool', 'Pre-schools']];

export default function BlockPage() {
  const { blockId } = useParams();
  const [sp] = useSearchParams();
  const block = useApi(`/api/blocks/${blockId}`);
  const b = block.data;

  if (block.error) return <Problem error={friendly(block.error)} />;
  if (!b) return <p className="hint">Loading building…</p>;

  const flatTypes = (b.price_summary || []).map((p) => p.flat_type);
  const focusType = sp.get('flat_type') && flatTypes.includes(sp.get('flat_type')) ? sp.get('flat_type') : flatTypes[0];

  return (
    <article className="block-page">
      <header className="block-head">
        <BlockArt number={b.address.block_no} storeys={b.max_storey} seed={b.block_id} className="block-art-lg" />
        <div>
          <h1>Blk {b.address.block_no} {title(b.address.street_name)}</h1>
          <p className="town">{title(b.address.town)}</p>
          <p className="facts">
            <span>Lease from {b.lease_commence_year}</span>
            {b.remaining_lease_years != null && <span>{b.remaining_lease_years} years left</span>}
            <span>{b.reviews_available === false ? 'Reviews unavailable right now'
              : b.reviews?.count ? `${b.reviews.average.toFixed(1)} of 5 from ${b.reviews.count} reviews` : 'No reviews yet'}</span>
          </p>
          <ul className="amenity-chips" aria-label="Nearest amenities">
            {[['mrt', 'MRT'], ['school', 'Primary school'], ['hawker', 'Hawker centre'], ['park', 'Park'],
              ['supermarket', 'Supermarket'], ['clinic', 'Clinic'], ['preschool', 'Pre-school']].map(([k, label]) => (
              b.amenities?.nearest_m?.[k] != null && (
                <li key={k}><Icon name={k} /> {label} <strong>{metres(b.amenities.nearest_m[k])}</strong></li>
              )
            ))}
          </ul>
        </div>
      </header>

      <KeyDetails block={b} initial={focusType} />
      <ForSale block={b} flatTypes={flatTypes} />

      <div className="block-grid">
        <section className="panel">
          <h2>Prices in the last 2 years</h2>
          <PriceTable rows={b.price_summary} />
          <WatchButton blockId={b.block_id} flatTypes={flatTypes} initial={focusType} />
        </section>
        <Nearby block={b} />
      </div>

      <Trend town={b.address.town} flatTypes={flatTypes} initial={focusType} />
      <Sales blockId={b.block_id} />
      {b.reviews_available === false ? (
        // MongoDB is down and this page came from PostgreSQL, which has no reviews.
        <section className="panel reviews">
          <h2>Residents’ reviews</h2>
          <p className="hint">Reviews are temporarily unavailable. Everything else on this page is up to date.</p>
        </section>
      ) : (
        <Reviews blockId={b.block_id} onChange={block.reload} />
      )}
    </article>
  );
}

function PriceTable({ rows }) {
  if (!rows?.length) return <p className="hint">No sales in the last 2 years.</p>;
  return (
    <table className="data">
      <thead><tr><th>Flat type</th><th>Median</th><th>Per m²</th><th>Sales</th><th>vs similar flats</th></tr></thead>
      <tbody>
        {rows.map((p) => (
          <tr key={p.flat_type}>
            <td>{flatLabel(p.flat_type)}</td>
            <td>{money(p.median_price)}</td>
            <td>{money(p.median_psm)}</td>
            <td>{p.txn_count}</td>
            <td className={p.premium_vs_comparables_pct < 0 ? 'good' : p.premium_vs_comparables_pct > 0 ? 'bad' : ''}>
              {p.premium_vs_comparables_pct == null ? 'not enough data'
                : `${p.premium_vs_comparables_pct > 0 ? '+' : ''}${Number(p.premium_vs_comparables_pct).toFixed(1)}%`}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function WatchButton({ blockId, flatTypes, initial }) {
  const { user } = useAuth();
  const all = useApi(user ? '/api/flat-types' : null);
  const [type, setType] = useState(initial);
  const [target, setTarget] = useState('');
  const [msg, setMsg] = useState(null);
  if (!user) return <p className="note"><Link to="/account">Log in</Link> to add this building to your watchlist.</p>;
  const save = async (e) => {
    e.preventDefault();
    const ft = all.data?.find((f) => f.name === type);
    try {
      await api('/api/me/watchlist', { method: 'POST', body: {
        block_id: blockId, flat_type_id: ft?.flat_type_id, target_price: target ? Number(target) : null } });
      setMsg('Added to your watchlist.');
    } catch (err) { setMsg(friendly(err)); }
  };
  return (
    <form className="inline-form" onSubmit={save}>
      <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Flat type">
        {flatTypes.map((t) => <option key={t} value={t}>{flatLabel(t)}</option>)}
      </select>
      <input type="number" min="1" step="1" placeholder="Alert me below $" value={target}
             onChange={(e) => setTarget(e.target.value)} aria-label="Target price" />
      <button type="submit">Watch</button>
      {msg && <span className="note">{msg}</span>}
    </form>
  );
}

function Nearby({ block }) {
  const [type, setType] = useState('mrt');
  const radius = type === 'park' ? 1500 : 1000;
  const list = useApi(`/api/blocks/${block.block_id}/nearby`, { type, radius });
  const here = block.location?.coordinates;

  return (
    <section className="panel nearby">
      <h2>Nearby</h2>
      <div className="tabs" role="tablist">
        {AMENITIES.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={type === k} className={type === k ? 'on' : ''}
                  onClick={() => setType(k)}><Icon name={k} size={16} /> {label}</button>
        ))}
      </div>
      {here ? (
        <MapContainer key={`${block.block_id}`} center={[here[1], here[0]]} zoom={15} scrollWheelZoom={false} className="map"
                      maxBounds={ONEMAP_BOUNDS} maxBoundsViscosity={1}>
          <KeepInsideSingapore />
          <TileLayer url="https://www.onemap.gov.sg/maps/tiles/Default/{z}/{x}/{y}.png" maxZoom={19} minZoom={11}
                     attribution='Map: <a href="https://www.onemap.gov.sg/">OneMap</a> © Singapore Land Authority' />
          <CircleMarker center={[here[1], here[0]]} radius={9} pathOptions={{ className: 'pin-home' }}>
            <Tooltip>Block {block.address.block_no}</Tooltip>
          </CircleMarker>
          {(list.data || []).map((a) => (
            <CircleMarker key={a.id} center={[a.location.coordinates[1], a.location.coordinates[0]]} radius={6}
                          pathOptions={{ className: 'pin' }}>
              <Tooltip>{a.name} · {metres(a.distance_m)}</Tooltip>
            </CircleMarker>
          ))}
        </MapContainer>
      ) : <p className="hint">This building has no verified location, so it can’t be mapped.</p>}

      {list.data?.length === 0 && <p className="hint">None within {metres(radius)}.</p>}
      <ul className="near-list">
        {(list.data || []).map((a) => (
          <li key={a.id}><span>{a.name}</span><span>{metres(a.distance_m)}</span></li>
        ))}
      </ul>
    </section>
  );
}

function Trend({ town, flatTypes, initial }) {
  const [type, setType] = useState(initial);
  const trend = useApi('/api/market/trend', { town, flat_type: type, years: 10 });
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title(town)} prices over 10 years</h2>
        <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Flat type">
          {flatTypes.map((t) => <option key={t} value={t}>{flatLabel(t)}</option>)}
        </select>
      </div>
      <div className="chart">
        <ResponsiveContainer width="100%" height={260}>
          <LineChart data={trend.data || []} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
            <CartesianGrid stroke={CHART.grid} vertical={false} />
            {/* One tick per year (each January), so labels never repeat. */}
            <XAxis dataKey="month" ticks={(trend.data || []).filter((d) => d.month.endsWith('-01')).map((d) => d.month)}
                   tickFormatter={(m) => m.slice(0, 4)} stroke={CHART.muted} />
            <YAxis tickFormatter={(v) => `$${Math.round(v / 1000)}k`} width={56} stroke={CHART.muted} domain={['auto', 'auto']} />
            <ChartTip formatter={(v) => money(v)} labelFormatter={(m) => m} />
            <Line type="monotone" dataKey="median_price" name="Median price" dot={false} stroke={CHART.ink} strokeWidth={2} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <p className="note">Median resale price each month across {title(town)}.</p>
    </section>
  );
}

function Sales({ blockId }) {
  const sales = useApi(`/api/blocks/${blockId}/sales`, { months: 24 });
  return (
    <section className="panel">
      <h2>Recent sales in this building</h2>
      {sales.data?.length === 0 && <p className="hint">No sales in the last 2 years.</p>}
      <div className="table-scroll">
        <table className="data">
          <thead><tr><th>Month</th><th>Type</th><th>Storey</th><th>Area</th><th>Price</th><th>Per m²</th></tr></thead>
          <tbody>
            {(sales.data || []).map((s, i) => (
              <tr key={i}>
                <td>{s.sale_month.slice(0, 7)}</td>
                <td>{flatLabel(s.flat_type)}</td>
                <td>{s.storey_low}–{s.storey_high}</td>
                <td>{s.floor_area_sqm} m²</td>
                <td>{money(s.resale_price)}</td>
                <td>{money(s.price_per_sqm)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// Usual layout of each HDB flat type. These describe the flat TYPE, not one unit:
// our data is sales records, which don't list rooms.
const LAYOUT = {
  '1 ROOM': ['Studio', '1'],
  '2 ROOM': ['1', '1'],
  '3 ROOM': ['2', '1 or 2'],
  '4 ROOM': ['3', '2'],
  '5 ROOM': ['3, plus a study in many', '2'],
  EXECUTIVE: ['3, plus a study or utility room', '2'],
  'MULTI GENERATION': ['4', '3'],
};

const monthName = (d) => new Date(d).toLocaleDateString('en-SG', { month: 'short', year: 'numeric' });
// "MODEL A" -> "Model A", keeping HDB's acronyms: "DBSS", "3Gen"
const model = (m) => title(m).replace(/\bDbss\b/, 'DBSS').replace(/\b3gen\b/, '3Gen');
const sqm = (v) => `${Number(v).toFixed(0)} m²`;
// About 80 m a minute, the usual planning figure for walking.
const walk = (m) => `${metres(m)}, about ${Math.max(1, Math.round(m / 80))} min walk`;

// "Key details" and "About this building": facts worked out from every recorded
// sale in the building (Postgres) plus the building's MongoDB profile.
function KeyDetails({ block, initial }) {
  const details = useApi(`/api/blocks/${block.block_id}/details`);
  const rows = details.data || [];
  const [picked, setPicked] = useState(initial);
  if (!rows.length) return null;
  const d = rows.find((r) => r.flat_type === picked) || rows[0];
  const price = (block.price_summary || []).find((p) => p.flat_type === d.flat_type);
  const [beds, baths] = LAYOUT[d.flat_type] || ['–', '–'];
  const near = block.amenities?.nearest_m || {};
  const leaseLeft = block.remaining_lease_years;
  const area = Number(d.area_min) === Number(d.area_max) ? sqm(d.area_typical)
    : `${sqm(d.area_min)} to ${sqm(d.area_max)}, usually ${sqm(d.area_typical)}`;

  const facts = [
    ['Town', title(block.address.town)],
    ['Storey range', `${d.storey_min} to ${d.storey_max}`, 'Floors of the flats sold in this building'],
    ['Remaining lease', leaseLeft != null ? `About ${leaseLeft} years` : '–', `99-year lease from ${block.lease_commence_year}`],
    ['Floor area', area],
    ['Flat model', d.flat_models.slice(0, 2).map(model).join(', ') + (d.flat_models.length > 2 ? ` and ${d.flat_models.length - 2} more` : '')],
    ['Bedrooms', beds, `Usual for a ${flatLabel(d.flat_type)} flat`],
    ['Bathrooms', baths, `Usual for a ${flatLabel(d.flat_type)} flat`],
    ['Sales recorded', `${d.sales}`, `${monthName(d.first_sale)} to ${monthName(d.last_sale)}`],
  ];

  // A plain-language summary, written only from the numbers above.
  const sentences = [
    `Blk ${block.address.block_no} ${title(block.address.street_name)} is in ${title(block.address.town)}, on a 99-year lease that began in ${block.lease_commence_year}${leaseLeft != null ? `, so about ${leaseLeft} years are left` : ''}.`,
    `Its ${flatLabel(d.flat_type)} flats are usually ${sqm(d.area_typical)}${d.flat_models[0] ? ` (mostly ${model(d.flat_models[0])})` : ''}, on floors ${d.storey_min} to ${d.storey_max}.`,
    price && `In the last 2 years, ${price.txn_count} sold for a median of ${money(price.median_price)}${
      price.premium_vs_comparables_pct == null ? '' : Math.abs(price.premium_vs_comparables_pct) < 0.05
        ? ', in line with similar flats nearby'
        : `, ${Math.abs(price.premium_vs_comparables_pct).toFixed(1)}% ${price.premium_vs_comparables_pct < 0 ? 'below' : 'above'} similar flats nearby`}.`,
    near.mrt != null && `The nearest MRT station is ${walk(near.mrt)}${near.hawker != null ? `, and the nearest hawker centre ${walk(near.hawker)}` : ''}.`,
  ].filter(Boolean);

  return (
    <section className="panel key-details">
      <div className="panel-head">
        <h2>Key details</h2>
        {rows.length > 1 && (
          <div className="tabs" role="tablist" aria-label="Flat type">
            {rows.map((r) => (
              <button key={r.flat_type} type="button" role="tab" aria-selected={r.flat_type === d.flat_type}
                      className={r.flat_type === d.flat_type ? 'on' : ''} onClick={() => setPicked(r.flat_type)}>
                {flatLabel(r.flat_type)}
              </button>
            ))}
          </div>
        )}
      </div>
      <dl className="facts-grid">
        {facts.map(([label, value, hint]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}{hint && <small>{hint}</small>}</dd>
          </div>
        ))}
      </dl>
      <h2>About this building</h2>
      <p className="about">{sentences.join(' ')}</p>
      <p className="note">Worked out from HDB’s resale records. Bedrooms and bathrooms are what is usual for the flat type; individual flats can differ.</p>
    </section>
  );
}
