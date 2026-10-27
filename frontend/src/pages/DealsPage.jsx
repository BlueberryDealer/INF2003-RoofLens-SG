import { useState } from 'react';
import { Link } from 'react-router-dom';
import { VsMedian, sgDay, sgTime } from '../components/ForSale';
import { Problem, flatLabel, money, title } from '../components/ui';
import { useApi } from '../hooks/useApi';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';

const STATUS = { open: 'For sale', under_offer: 'Under offer', sold: 'Sold', withdrawn: 'Withdrawn',
                 pending: 'Waiting for the seller', accepted: 'Accepted', rejected: 'Declined', booked: 'Booked', cancelled: 'Cancelled',
                 done: 'Done' };

// A booked viewing whose time has passed has happened: shown as "Done", after the
// upcoming ones (soonest first), most recent first.
const isPast = (v) => new Date(v.starts_at) <= new Date();
const viewingStatus = (v) => (v.status === 'booked' && isPast(v) ? 'done' : v.status);
const byWhen = (a, b) => (isPast(a) - isPast(b))
  || (isPast(a) ? new Date(b.starts_at) - new Date(a.starts_at) : new Date(a.starts_at) - new Date(b.starts_at));

const address = (l) => `Blk ${l.block_no} ${title(l.street_name)}`;

export default function DealsPage() {
  const { user, ready } = useAuth();
  const data = useApi(user ? '/api/me/market' : null);
  const [error, setError] = useState(null);
  if (!ready) return null;
  if (!user) return <p className="hint"><Link to="/account?next=/deals">Log in</Link> to see your viewings and offers.</p>;

  // Every action is one request; the database decides whether it is allowed.
  const act = async (path, body, method = 'POST') => {
    setError(null);
    try { await api(path, { method, body }); } catch (err) { setError(friendly(err)); }
    data.reload();
  };

  const selling = data.data?.selling || [];
  const buying = data.data?.buying || [];
  return (
    <div className="deals">
      <h1 className="page-title">Viewings &amp; offers</h1>
      <Problem error={error || (data.error && friendly(data.error))} />

      <section className="panel">
        <h2>Buying</h2>
        {data.data && buying.length === 0 && (
          <p className="hint">No viewings or offers yet. Find a flat with <Link to="/">Search</Link>, then book a viewing from its page.</p>
        )}
        <ul className="deal-list">
          {buying.map((l) => (
            <li key={l.listing_id} className="deal">
              <DealHead l={l} />
              {[...l.viewings].sort(byWhen).map((v) => (
                <p key={v.viewing_id} className="deal-row">
                  <span>{isPast(v) ? 'Viewed' : 'Viewing'} {sgDay(v.starts_at)}, {sgTime(v.starts_at)}</span>
                  <span className={`pill ${viewingStatus(v)}`}>{STATUS[viewingStatus(v)]}</span>
                  {v.status === 'booked' && !isPast(v) && (
                    <button type="button" className="link danger" onClick={() => act(`/api/viewings/${v.viewing_id}/cancel`)}>Cancel</button>
                  )}
                </p>
              ))}
              {l.offers.map((o) => (
                <p key={o.offer_id} className="deal-row">
                  <span>Your offer <strong>{money(o.amount)}</strong></span>
                  <span className={`pill ${o.status}`}>{STATUS[o.status]}</span>
                  {o.status === 'pending' && (
                    <button type="button" className="link danger" onClick={() => act(`/api/offers/${o.offer_id}/withdraw`)}>Withdraw</button>
                  )}
                </p>
              ))}
            </li>
          ))}
        </ul>
      </section>

      <section className="panel">
        <h2>Selling</h2>
        {data.data && selling.length === 0 && (
          <p className="hint">You have no flats listed. Open your building’s page and choose “Sell a flat here”.</p>
        )}
        <ul className="deal-list">
          {selling.map((l) => (
            <li key={l.listing_id} className="deal">
              <DealHead l={l} seller />
              <p className="row">
                {l.status === 'open' && (
                  <button type="button" className="danger" onClick={() => act(`/api/listings/${l.listing_id}`, { status: 'withdrawn' }, 'PATCH')}>Withdraw listing</button>
                )}
                {l.status === 'under_offer' && (
                  <button type="button" className="primary" onClick={() => act(`/api/listings/${l.listing_id}`, { status: 'sold' }, 'PATCH')}>Mark as sold</button>
                )}
              </p>
              {l.offers.length > 0 && (
                <table className="data">
                  <thead><tr><th>Offer from</th><th>Amount</th><th>vs asking</th><th>Status</th><th /></tr></thead>
                  <tbody>
                    {l.offers.map((o) => (
                      <tr key={o.offer_id}>
                        <td>{o.buyer}</td>
                        <td>{money(o.amount)}</td>
                        <td>{(100 * (o.amount / l.asking_price - 1)).toFixed(1)}%</td>
                        <td><span className={`pill ${o.status}`}>{STATUS[o.status] === 'Waiting for the seller' ? 'New' : STATUS[o.status]}</span></td>
                        <td className="row">
                          {o.status === 'pending' && l.status === 'open' && (
                            <>
                              <button type="button" className="primary" onClick={() => act(`/api/offers/${o.offer_id}/accept`)}>Accept</button>
                              <button type="button" onClick={() => act(`/api/offers/${o.offer_id}/reject`)}>Decline</button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {l.viewings.filter((v) => v.status === 'booked').sort(byWhen).map((v) => (
                <p key={v.viewing_id} className={isPast(v) ? 'deal-row past' : 'deal-row'}>
                  <span>{v.buyer} {isPast(v) ? 'viewed' : 'viewing'} {sgDay(v.starts_at)}, {sgTime(v.starts_at)}</span>
                  {isPast(v) && <span className="pill done">Done</span>}
                  {!isPast(v) && (
                    <button type="button" className="link danger" onClick={() => act(`/api/viewings/${v.viewing_id}/cancel`)}>Cancel</button>
                  )}
                </p>
              ))}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function DealHead({ l, seller = false }) {
  return (
    <div className="deal-head">
      <div>
        <h3><Link to={`/blocks/${l.block_id}?flat_type=${encodeURIComponent(l.flat_type)}#for-sale`}>{address(l)}</Link></h3>
        <p className="town">{title(l.town_name)} · {flatLabel(l.flat_type)}, floor {l.storey}, {Number(l.floor_area_sqm).toFixed(0)} m²</p>
      </div>
      <div className="deal-price">
        <strong>{money(l.asking_price)}</strong>
        <span className={`pill ${l.status}`}>{STATUS[l.status]}</span>
        {seller && <VsMedian pct={l.vs_median_pct} />}
      </div>
    </div>
  );
}
