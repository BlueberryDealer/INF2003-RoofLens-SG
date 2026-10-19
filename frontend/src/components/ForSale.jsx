import { useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';
import { Problem, flatLabel, money } from './ui';

// Dates and times are always shown in Singapore time, whatever the browser's zone.
const TZ = 'Asia/Singapore';
export const sgDay = (d) => new Date(d).toLocaleDateString('en-SG', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short' });
export const sgTime = (d) => new Date(d).toLocaleTimeString('en-SG', { timeZone: TZ, hour: 'numeric', minute: '2-digit' });
const ymd = (ms) => new Intl.DateTimeFormat('en-CA', { timeZone: TZ }).format(new Date(ms));   // 2026-10-21
const TIMES = Array.from({ length: 20 }, (_, i) => `${String(10 + Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`);

export function VsMedian({ pct }) {
  if (pct == null) return null;
  // Within 2% either way is an ordinary asking price, not a signal.
  if (Math.abs(pct) < 2) return <span className="tag">About the recent median here</span>;
  return (
    <span className={pct < 0 ? 'tag good' : 'tag bad'}>
      {Math.abs(pct).toFixed(1)}% {pct < 0 ? 'below' : 'above'} the recent median here
    </span>
  );
}

function LoginFirst({ what }) {
  const { pathname, search } = useLocation();
  return (
    <p className="note">
      <Link to={`/account?next=${encodeURIComponent(pathname + search)}`}>Log in</Link> to {what}.
    </p>
  );
}

// Flats for sale in one building, with booking and offers.
export default function ForSale({ block, flatTypes }) {
  const { user } = useAuth();
  const list = useApi(`/api/listings`, { block_id: block.block_id, u: user?.user_id });
  const [selling, setSelling] = useState(false);
  const rows = list.data || [];

  return (
    <section className="panel for-sale" id="for-sale">
      <div className="panel-head">
        <h2>Flats for sale here {rows.length > 0 && <small>({rows.length})</small>}</h2>
        <button type="button" onClick={() => setSelling((s) => !s)}>{selling ? 'Cancel' : 'Sell a flat here'}</button>
      </div>
      {selling && (user ? <SellForm block={block} flatTypes={flatTypes} onDone={() => { setSelling(false); list.reload(); }} />
                        : <LoginFirst what="list your flat" />)}
      <Problem error={list.error && friendly(list.error)} />
      {list.data && rows.length === 0 && <p className="hint">No flats for sale in this building right now.</p>}
      <ul className="listings">
        {rows.map((l) => <Listing key={l.listing_id} l={l} onChange={list.reload} />)}
      </ul>
    </section>
  );
}

function Listing({ l, onChange }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(null);     // 'view' | 'offer' | null
  return (
    <li className="listing">
      <div className="listing-main">
        <p className="listing-title">
          <strong>{money(l.asking_price)}</strong>
          <span>{flatLabel(l.flat_type)}, floor {l.storey}, {Number(l.floor_area_sqm).toFixed(0)} m²</span>
          {l.status === 'under_offer' && <span className="pill">Under offer</span>}
        </p>
        <p className="facts"><VsMedian pct={l.vs_median_pct} /></p>
        {l.description && <p className="listing-desc">{l.description}</p>}
      </div>
      <div className="listing-actions">
        {l.is_mine ? <Link to="/deals" className="button">Your listing: manage</Link>
          : l.status !== 'open' ? <span className="note">An offer has been accepted.</span>
            : (
              <>
                <button type="button" className={open === 'view' ? 'primary' : ''} onClick={() => setOpen(open === 'view' ? null : 'view')}>Book a viewing</button>
                <button type="button" className={open === 'offer' ? 'primary' : ''} onClick={() => setOpen(open === 'offer' ? null : 'offer')}>Make an offer</button>
              </>
            )}
      </div>
      {open === 'view' && (user ? <SlotPicker listing={l} /> : <LoginFirst what="book a viewing" />)}
      {open === 'offer' && (user ? <OfferForm listing={l} onDone={onChange} /> : <LoginFirst what="make an offer" />)}
    </li>
  );
}

// Next 7 days x 30-minute slots, 10:00 to 19:30. Taken slots come from the
// database without names; the booking itself is decided by the database too.
function SlotPicker({ listing }) {
  const taken = useApi(`/api/listings/${listing.listing_id}/taken`, { days: 8 });
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => ymd(Date.now() + (i + 1) * 86400000)), []);
  const [day, setDay] = useState(days[0]);
  const [pick, setPick] = useState(null);
  const [msg, setMsg] = useState(null);
  const [error, setError] = useState(null);
  const busy = new Set((taken.data || []).map((t) => new Date(t).getTime()));

  const book = async () => {
    setError(null);
    try {
      const { data } = await api(`/api/listings/${listing.listing_id}/viewings`, { method: 'POST', body: { starts_at: pick } });
      setMsg(`Booked for ${sgDay(data.starts_at)} at ${sgTime(data.starts_at)}. It's in Viewings & offers.`);
      setPick(null);
    } catch (err) {
      setError(friendly(err));
      setPick(null);
    }
    taken.reload();
  };

  return (
    <div className="slot-picker">
      <div className="tabs" role="tablist" aria-label="Day">
        {days.map((d) => (
          <button key={d} type="button" role="tab" aria-selected={d === day} className={d === day ? 'on' : ''}
                  onClick={() => { setDay(d); setPick(null); }}>{sgDay(`${d}T12:00:00+08:00`)}</button>
        ))}
      </div>
      <div className="slots" role="listbox" aria-label="Start time">
        {TIMES.map((t) => {
          const iso = `${day}T${t}:00+08:00`;
          const isTaken = busy.has(new Date(iso).getTime());
          return (
            <button key={t} type="button" role="option" aria-selected={pick === iso} disabled={isTaken}
                    className={pick === iso ? 'on' : ''} title={isTaken ? 'Already booked' : undefined}
                    onClick={() => setPick(iso)}>{t}</button>
          );
        })}
      </div>
      <p className="row">
        <button type="button" className="primary" disabled={!pick} onClick={book}>
          {pick ? `Book ${sgDay(pick)}, ${sgTime(pick)}` : 'Choose a time'}
        </button>
        <span className="note">Viewings last 30 minutes.</span>
      </p>
      <Problem error={error} />
      {msg && <p className="success" role="status">{msg}</p>}
    </div>
  );
}

function OfferForm({ listing, onDone }) {
  const [amount, setAmount] = useState(Math.round(listing.asking_price / 1000) * 1000);
  const [msg, setMsg] = useState(null);
  const [error, setError] = useState(null);
  const submit = async (e) => {
    e.preventDefault();
    setError(null);
    try {
      await api(`/api/listings/${listing.listing_id}/offers`, { method: 'POST', body: { amount: Number(amount) } });
      setMsg(`Offer of ${money(amount)} sent. The seller will accept or decline it in their Viewings & offers page.`);
      onDone?.();
    } catch (err) { setError(friendly(err)); }
  };
  return (
    <form className="offer-form" onSubmit={submit}>
      <label className="field"><span>Your offer</span>
        <input type="number" min="1000" step="1000" value={amount} onChange={(e) => setAmount(e.target.value)} required />
      </label>
      <button type="submit" className="primary">Send offer</button>
      <Problem error={error} />
      {msg && <p className="success" role="status">{msg}</p>}
    </form>
  );
}

function SellForm({ block, flatTypes, onDone }) {
  const all = useApi('/api/flat-types');
  const details = useApi(`/api/blocks/${block.block_id}/details`);
  const types = (all.data || []).filter((f) => flatTypes.includes(f.name));
  const [form, setForm] = useState({ flat_type: flatTypes[0], storey: '', floor_area_sqm: '', asking_price: '', description: '' });
  const [error, setError] = useState(null);
  const d = (details.data || []).find((x) => x.flat_type === form.flat_type);
  const median = (block.price_summary || []).find((p) => p.flat_type === form.flat_type)?.median_price;
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    setError(null);
    const ft = types.find((t) => t.name === form.flat_type);
    try {
      await api('/api/listings', { method: 'POST', body: {
        block_id: block.block_id, flat_type_id: ft?.flat_type_id, storey: Number(form.storey),
        floor_area_sqm: Number(form.floor_area_sqm || d?.area_typical), asking_price: Number(form.asking_price),
        description: form.description || null } });
      onDone();
    } catch (err) { setError(friendly(err)); }
  };

  return (
    <form className="sell-form" onSubmit={submit}>
      <label className="field"><span>Flat type</span>
        <select value={form.flat_type} onChange={set('flat_type')}>
          {flatTypes.map((t) => <option key={t} value={t}>{flatLabel(t)}</option>)}
        </select></label>
      <label className="field"><span>Floor</span>
        <input type="number" min="1" max="60" value={form.storey} onChange={set('storey')} required
               placeholder={d ? `${d.storey_min} to ${d.storey_max}` : ''} /></label>
      <label className="field"><span>Floor area (m²)</span>
        <input type="number" min="20" max="400" step="0.1" value={form.floor_area_sqm} onChange={set('floor_area_sqm')}
               placeholder={d ? String(Number(d.area_typical)) : ''} /></label>
      <label className="field"><span>Asking price</span>
        <input type="number" min="1000" step="1000" value={form.asking_price} onChange={set('asking_price')} required
               placeholder={median ? String(Math.round(median / 1000) * 1000) : ''} /></label>
      <label className="field wide"><span>Description (optional)</span>
        <textarea rows="2" maxLength="1000" value={form.description} onChange={set('description')} /></label>
      {median && <p className="note wide">Similar {flatLabel(form.flat_type)} flats here sold for a median of {money(median)} in the last 2 years.</p>}
      <Problem error={error} />
      <button type="submit" className="primary">List my flat</button>
    </form>
  );
}
