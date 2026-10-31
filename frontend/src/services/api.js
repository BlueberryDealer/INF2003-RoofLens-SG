// One place for every call to the RoofLens API.
// - Adds the login token (Authorization: Bearer ...) when there is one.
// - Sends a per-browser session id, used to group search events in MongoDB.
// - Times each call, so panels can show which database answered and how fast.
// - Turns the API's {error, detail} bodies into Error objects with a readable message.
// - When a database is unreachable (HTTP 503) or the server can't be reached at all,
//   fires a 'rooflens:outage' event so the status banner re-checks /api/health.

const TOKEN_KEY = 'rooflens.token';
const SESSION_KEY = 'rooflens.session';

function storage(fn, fallback = null) {
  try { return fn(window.localStorage); } catch { return fallback; }
}

export const getToken = () => storage((s) => s.getItem(TOKEN_KEY));
export const setToken = (t) => storage((s) => (t ? s.setItem(TOKEN_KEY, t) : s.removeItem(TOKEN_KEY)));

function sessionId() {
  let id = storage((s) => s.getItem(SESSION_KEY));
  if (!id) {
    id = crypto.randomUUID();
    storage((s) => s.setItem(SESSION_KEY, id));
  }
  return id;
}

export class ApiError extends Error {
  constructor(status, code, detail) {
    super(typeof detail === 'string' ? detail : 'Please check the values and try again.');
    this.status = status;
    this.code = code;
    this.fields = Array.isArray(detail) ? detail : null; // FastAPI 422: per-field problems
  }
}

// Turn a database's constraint message into something a person can act on.
const FRIENDLY = {
  app_user_email_ci: 'An account with this email already exists.',
  app_user_email_format: 'That email address doesn’t look right.',
  watchlist_pkey: 'This flat type is already in your watchlist.',
  watchlist_target_positive: 'The target price must be more than 0.',
  watchlist_note_len: 'Notes can be up to 500 characters.',
  saved_search_user_id_name_key: 'You already have a saved search with this name.',
  viewing_no_double_booking: 'Someone has just booked that time. Please choose another slot.',
  viewing_buyer_not_twice: 'You already have a viewing at that time.',
  offer_one_pending_per_buyer: 'You already have an open offer on this flat. Withdraw it first to make a new one.',
  offer_one_accepted: 'An offer has already been accepted for this flat.',
  listing_price_positive: 'The asking price must be more than 0.',
  listing_storey_range: 'The floor must be between 1 and 60.',
  listing_area_range: 'Check the floor area.',
  offer_amount_positive: 'The offer must be more than 0.',
};

export const OUTAGE_EVENT = 'rooflens:outage';
export const SIGNED_OUT_EVENT = 'rooflens:signed-out';
const reportOutage = () => window.dispatchEvent(new Event(OUTAGE_EVENT));

export function friendly(err) {
  if (!(err instanceof ApiError)) return 'Something went wrong. Check your connection and try again.';
  if (err.code === 'network') return 'Can’t reach RoofLens right now. Check your connection and try again.';
  if (err.code === 'database_unavailable' || err.code === 'query_timeout') {
    return 'This part of RoofLens is temporarily unavailable. Please try again in a moment.';
  }
  const key = Object.keys(FRIENDLY).find((k) => err.message.includes(k));
  if (key) return FRIENDLY[key];
  if (err.code === 'try_again') return 'Lots of people are doing this right now. Please try again.';
  if (err.code === 'duplicate_review') return 'You have already reviewed this building. Edit your review instead.';
  if (err.code === 'invalid_review') return 'Choose a rating from 1 to 5 and use at most 10 tags.';
  if (err.fields) return 'Please check the highlighted values.';
  return err.message;
}

export async function api(path, { method = 'GET', body, params } = {}) {
  const url = new URL(path, window.location.origin);
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v);
  });
  const headers = { 'X-Session-Id': sessionId() };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const t0 = performance.now();
  let res;
  try {
    res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    reportOutage();                       // the API server itself is unreachable
    throw new ApiError(0, 'network', 'network error');
  }
  const ms = performance.now() - t0;
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && token) {    // the login expired (or the account is gone): sign out everywhere
      setToken(null);
      window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
    }
    if (res.status === 503 || res.status === 502 || res.status === 504) reportOutage();
    throw new ApiError(res.status, data?.error ?? (res.status >= 502 ? 'database_unavailable' : undefined),
                       data?.detail ?? res.statusText);
  }
  // Tells which database answered when MongoDB was down and Postgres stood in.
  return { data, ms, source: res.headers.get('X-Data-Source') };
}
