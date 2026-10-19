import { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Problem } from '../components/ui';
import { useAuth } from '../hooks/useAuth';
import { api, friendly } from '../services/api';

export default function AccountPage() {
  const { user, ready } = useAuth();
  if (!ready) return null;
  return user ? <Profile /> : <SignIn />;
}

function SignIn() {
  const { signIn } = useAuth();
  const navigate = useNavigate();
  const [sp] = useSearchParams();
  // Where to go after logging in: back to the page that asked (e.g. the search
  // you wanted to save). Only paths on this site are followed ("/...", not "//evil.com").
  const next = sp.get('next');
  const target = next && next.startsWith('/') && !next.startsWith('//') ? next : '/watchlist';
  const [mode, setMode] = useState(sp.get('mode') === 'register' ? 'register' : 'login');
  const [form, setForm] = useState({ email: '', display_name: '', password: '' });
  const [error, setError] = useState(null);
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    setError(null);
    try {
      if (mode === 'login') await signIn('/api/auth/login', { email: form.email, password: form.password });
      else await signIn('/api/auth/register', form);
      navigate(target, { replace: true });
    } catch (err) { setError(friendly(err)); }
  };

  return (
    <section className="panel narrow">
      <h1 className="page-title">{mode === 'login' ? 'Log in' : 'Create an account'}</h1>
      <form onSubmit={submit} className="stack">
        <label className="field"><span>Email</span>
          <input type="email" autoComplete="email" value={form.email} onChange={set('email')} required /></label>
        {mode === 'register' && (
          <label className="field"><span>Your name</span>
            <input value={form.display_name} onChange={set('display_name')} required /></label>
        )}
        <label className="field"><span>Password{mode === 'register' && ', at least 8 characters'}</span>
          <input type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                 value={form.password} onChange={set('password')} required /></label>
        <Problem error={error} />
        <button className="primary" type="submit">{mode === 'login' ? 'Log in' : 'Create account'}</button>
      </form>
      <p className="note">
        {mode === 'login' ? 'New here? ' : 'Already have an account? '}
        <button type="button" className="link" onClick={() => { setMode(mode === 'login' ? 'register' : 'login'); setError(null); }}>
          {mode === 'login' ? 'Create an account' : 'Log in'}
        </button>
      </p>
    </section>
  );
}

function Profile() {
  const { user, setUser, signOut } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState(user.display_name);
  const [msg, setMsg] = useState(null);
  const [confirming, setConfirming] = useState(false);

  const rename = async (e) => {
    e.preventDefault();
    try { setUser({ ...user, ...(await api('/api/me', { method: 'PATCH', body: { display_name: name } })).data }); setMsg('Name updated.'); }
    catch (err) { setMsg(friendly(err)); }
  };
  const remove = async () => {
    try { await api('/api/me', { method: 'DELETE' }); signOut(); navigate('/'); }
    catch (err) { setMsg(friendly(err)); }
  };

  return (
    <section className="panel narrow">
      <h1 className="page-title">Your account</h1>
      <p>{user.email}</p>
      <form className="inline-form" onSubmit={rename}>
        <input value={name} onChange={(e) => setName(e.target.value)} aria-label="Your name" required />
        <button type="submit">Save name</button>
      </form>
      {msg && <p className="note">{msg}</p>}
      <p className="row">
        <button type="button" onClick={() => { signOut(); navigate('/'); }}>Log out</button>
      </p>
      <div className="danger-zone">
        <h2>Delete account</h2>
        <p>This permanently deletes your account, your reviews, your watchlist and your saved searches.</p>
        {confirming ? (
          <p className="row">
            <button type="button" className="danger" onClick={remove}>Delete my account</button>
            <button type="button" onClick={() => setConfirming(false)}>Keep it</button>
          </p>
        ) : <button type="button" className="danger" onClick={() => setConfirming(true)}>Delete account…</button>}
      </div>
    </section>
  );
}
