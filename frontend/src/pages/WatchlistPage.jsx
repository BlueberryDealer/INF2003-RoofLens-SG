import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { BlockArt } from '../components/art';
import { Problem, flatLabel, money, priceRange, title, typeLabel } from '../components/ui';
import { useApi } from '../hooks/useApi';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';

export default function WatchlistPage() {
  const { user, ready } = useAuth();
  const list = useApi(user ? '/api/me/watchlist' : null);
  const searches = useApi(user ? '/api/me/searches' : null);
  if (!ready) return null;
  if (!user) return <p className="hint"><Link to="/account">Log in</Link> to see your watchlist and saved searches.</p>;

  const alerts = (list.data || []).filter((w) => w.alert_triggered).length;
  return (
    <div className="stack">
      <section className="panel">
        <div className="panel-head">
          <h1 className="page-title">Your watchlist</h1>
          {alerts > 0 && <p className="alert-count">{alerts} at or below your target price</p>}
        </div>
        <Problem error={list.error && friendly(list.error)} />
        {list.data?.length === 0 && <p className="hint">Nothing here yet. Open a building and choose Watch.</p>}
        <ul className="watch-list">
          {(list.data || []).map((w) => <WatchItem key={`${w.block_id}-${w.flat_type_id}`} w={w} onChange={list.reload} />)}
        </ul>
      </section>
      <SavedSearches searches={searches} />
    </div>
  );
}

function WatchItem({ w, onChange }) {
  const [editing, setEditing] = useState(false);
  const [target, setTarget] = useState(w.target_price ?? '');
  const [note, setNote] = useState(w.note ?? '');
  const [error, setError] = useState(null);
  const path = `/api/me/watchlist/${w.block_id}/${w.flat_type_id}`;
  const change = w.change_since_added_pct;

  const save = async (e) => {
    e.preventDefault();
    try {
      await api(path, { method: 'PATCH', body: { target_price: target === '' ? null : Number(target), note: note || null } });
      setEditing(false); onChange();
    } catch (err) { setError(friendly(err)); }
  };
  const remove = async () => {
    try { await api(path, { method: 'DELETE' }); onChange(); } catch (err) { setError(friendly(err)); }
  };

  return (
    <li className={w.alert_triggered ? 'watch alert' : 'watch'}>
      <BlockArt number={w.address.split(' ')[0]} seed={w.block_id} className="watch-art" label={false} />
      <div>
        <h3><Link to={`/blocks/${w.block_id}?flat_type=${encodeURIComponent(w.flat_type)}`}>Blk {title(w.address)}</Link></h3>
        <p className="town">{title(w.town)}, {flatLabel(w.flat_type)}</p>
        {w.note && !editing && <p className="note">{w.note}</p>}
      </div>
      <dl className="watch-numbers">
        <div><dt>Median now</dt><dd>{money(w.current_median)}</dd></div>
        <div><dt>Since you saved it</dt>
          <dd className={change < 0 ? 'good' : change > 0 ? 'bad' : ''}>
            {change == null ? '–' : `${change > 0 ? '+' : ''}${change}%`}</dd></div>
        <div><dt>Your target</dt><dd>{money(w.target_price)}</dd></div>
      </dl>
      {editing ? (
        <form className="inline-form" onSubmit={save}>
          <input type="number" placeholder="Target price" value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Target price" />
          <input placeholder="Note" value={note} onChange={(e) => setNote(e.target.value)} aria-label="Note" />
          <button className="primary" type="submit">Save changes</button>
          <button type="button" onClick={() => setEditing(false)}>Cancel</button>
        </form>
      ) : (
        <p className="row">
          <button type="button" onClick={() => setEditing(true)}>Edit</button>
          <button type="button" className="danger" onClick={remove}>Remove</button>
        </p>
      )}
      <Problem error={error} />
    </li>
  );
}

function SavedSearches({ searches }) {
  const navigate = useNavigate();
  const run = (params) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => q.set(k, Array.isArray(v) ? v.join(',') : v));
    navigate(`/?${q}`);
  };
  const remove = async (id) => { await api(`/api/me/searches/${id}`, { method: 'DELETE' }); searches.reload(); };
  return (
    <section className="panel">
      <h2>Saved searches</h2>
      {searches.data?.length === 0 && <p className="hint">Use “Save search profile” on the search page to run a search again later.</p>}
      <ul className="saved">
        {(searches.data || []).map((s) => (
          <SavedSearch key={s.search_id} s={s} onRun={() => run(s.params)} onDelete={() => remove(s.search_id)}
                       onRenamed={searches.reload} />
        ))}
      </ul>
    </section>
  );
}

// One saved search: run it, rename it (PATCH; the database checks the name's length
// and that it is unique for this user) or delete it.
function SavedSearch({ s, onRun, onDelete, onRenamed }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(s.name);
  const [error, setError] = useState(null);
  const rename = async (e) => {
    e.preventDefault();
    try {
      await api(`/api/me/searches/${s.search_id}`, { method: 'PATCH', body: { name } });
      setEditing(false); setError(null); onRenamed();
    } catch (err) {
      setError(friendly(err));
    }
  };
  if (editing) {
    return (
      <li>
        <form className="row" onSubmit={rename}>
          <input value={name} onChange={(e) => setName(e.target.value)} aria-label="Name" maxLength={60} required />
          <button type="submit" className="primary">Save</button>
          <button type="button" onClick={() => { setEditing(false); setName(s.name); setError(null); }}>Cancel</button>
        </form>
        <Problem error={error} />
      </li>
    );
  }
  return (
    <li>
      <span><strong>{s.name}</strong> {typeLabel(s.params.flat_type)}, {priceRange(s.params.budget_min, s.params.budget_max).toLowerCase()}</span>
      <span className="row">
        <button type="button" className="primary" onClick={onRun}>Run</button>
        <button type="button" onClick={() => setEditing(true)}>Rename</button>
        <button type="button" className="danger" onClick={onDelete}>Delete</button>
      </span>
    </li>
  );
}
