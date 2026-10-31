import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Problem } from './ui';
import { useApi } from '../hooks/useApi';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';

// Aspects are optional and free-form in MongoDB: a review can rate any subset.
const ASPECTS = [['noise', 'Quiet'], ['transport', 'Transport'], ['cleanliness', 'Cleanliness'],
                 ['maintenance', 'Maintenance'], ['amenities', 'Shops & amenities']];

export default function Reviews({ blockId, onChange }) {
  const { user } = useAuth();
  const [sort, setSort] = useState('recent');
  const list = useApi(`/api/blocks/${blockId}/reviews`, { sort });
  const mine = user && list.data?.find((r) => r.user_id === user.user_id);
  const refresh = () => { list.reload(); onChange?.(); };

  return (
    <section className="panel reviews">
      <div className="panel-head">
        <h2>Residents’ reviews</h2>
        <select value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort reviews">
          <option value="recent">Newest first</option>
          <option value="helpful">Most helpful first</option>
        </select>
      </div>

      {!user && <p className="note"><Link to="/account">Log in</Link> to write a review.</p>}
      {user && !mine && <ReviewForm blockId={blockId} onSaved={refresh} />}

      {list.data?.length === 0 && <p className="hint">No reviews yet.</p>}
      <ul className="review-list">
        {(list.data || []).map((r) => (
          <ReviewItem key={r._id} r={r} own={user?.user_id === r.user_id} blockId={blockId} onChanged={refresh} />
        ))}
      </ul>
    </section>
  );
}

function ReviewForm({ blockId, existing, onSaved, onCancel }) {
  const [rating, setRating] = useState(existing?.rating ?? 4);
  const [aspects, setAspects] = useState(existing?.aspects ?? {});
  const [tags, setTags] = useState((existing?.tags ?? []).join(', '));
  const [text, setText] = useState(existing?.text ?? '');
  const [error, setError] = useState(null);

  const save = async (e) => {
    e.preventDefault();
    const body = { rating: Number(rating), aspects, text: text || undefined,
                   tags: tags ? tags.split(',').map((t) => t.trim()).filter(Boolean) : undefined };
    try {
      if (existing) await api(`/api/reviews/${existing._id}`, { method: 'PATCH', body });
      else await api(`/api/blocks/${blockId}/reviews`, { method: 'POST', body });
      onSaved();
    } catch (err) { setError(friendly(err)); }
  };

  return (
    <form className="review-form" onSubmit={save}>
      <fieldset className="field">
        <legend>Your rating</legend>
        <StarPicker value={Number(rating)} onChange={setRating} />
      </fieldset>
      <fieldset className="field">
        <legend>Rate any of these (optional)</legend>
        <div className="aspects">
          {ASPECTS.map(([k, label]) => (
            <label key={k}>
              <span>{label}</span>
              <select value={aspects[k] ?? ''} onChange={(e) => {
                const v = e.target.value;
                setAspects((a) => { const n = { ...a }; if (v) n[k] = Number(v); else delete n[k]; return n; });
              }}>
                <option value="">–</option>
                {[1, 2, 3, 4, 5].map((n) => <option key={n}>{n}</option>)}
              </select>
            </label>
          ))}
        </div>
      </fieldset>
      <label className="field"><span>Tags, comma-separated</span>
        <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="quiet, near MRT" />
      </label>
      <label className="field"><span>Your review</span>
        <textarea rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <Problem error={error} />
      <div className="row">
        <button className="primary" type="submit">{existing ? 'Save changes' : 'Post review'}</button>
        {onCancel && <button type="button" onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
}

function StarPicker({ value, onChange }) {
  return (
    <div className="star-picker" role="radiogroup" aria-label="Rating">
      {[1, 2, 3, 4, 5].map((n) => (
        <button key={n} type="button" role="radio" aria-checked={value === n} aria-label={`${n} of 5`}
                className={n <= value ? 'on' : ''} onClick={() => onChange(n)}>★</button>
      ))}
    </div>
  );
}

function ReviewItem({ r, own, blockId, onChanged }) {
  const { user } = useAuth();
  const [editing, setEditing] = useState(false);
  const [votes, setVotes] = useState(r.helpful_votes ?? 0);
  const [voted, setVoted] = useState(false);     // the server counts one vote per user anyway
  const [error, setError] = useState(null);

  if (editing) {
    return <li><ReviewForm blockId={blockId} existing={r} onSaved={() => { setEditing(false); onChanged(); }}
                           onCancel={() => setEditing(false)} /></li>;
  }
  const remove = async () => {
    try { await api(`/api/reviews/${r._id}`, { method: 'DELETE' }); onChanged(); }
    catch (err) { setError(friendly(err)); }
  };
  const helpful = async () => {
    try { setVotes((await api(`/api/reviews/${r._id}/helpful`, { method: 'POST' })).data.helpful_votes); setVoted(true); }
    catch (err) { setError(friendly(err)); }
  };
  return (
    <li className="review">
      <p className="stars" aria-label={`${r.rating} of 5`}>{'★'.repeat(r.rating)}<span>{'★'.repeat(5 - r.rating)}</span></p>
      {r.text && <p>{r.text}</p>}
      {r.aspects && (
        <p className="aspect-line">
          {Object.entries(r.aspects).map(([k, v]) => <span key={k}>{(ASPECTS.find(([a]) => a === k)?.[1]) || k} {v}/5</span>)}
        </p>
      )}
      {r.tags?.length > 0 && <p className="tags">{r.tags.map((t) => <span key={t}>{t}</span>)}</p>}
      <p className="review-meta">
        {new Date(r.created_at).toLocaleDateString('en-SG', { day: 'numeric', month: 'short', year: 'numeric' })}
        {user && !own && <button type="button" className="link" onClick={helpful} disabled={voted}>Helpful ({votes})</button>}
        {own && <button type="button" className="link" onClick={() => setEditing(true)}>Edit</button>}
        {own && <button type="button" className="link danger" onClick={remove}>Delete</button>}
      </p>
      <Problem error={error} />
    </li>
  );
}
