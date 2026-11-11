import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { api, getToken, setToken, SIGNED_OUT_EVENT } from '../services/api';

const AuthContext = createContext(null);
const RETRY_MS = 5000;           // matches the API's Retry-After on a 503

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);
  const retry = useRef(null);

  const refresh = useCallback(async () => {
    clearTimeout(retry.current);
    if (!getToken()) { setUser(null); setReady(true); return; }
    try {
      setUser((await api('/api/me')).data);
    } catch (err) {
      setUser(null);
      if (err?.status === 401) {
        setToken(null);          // expired token, or the account was deleted
      } else {
        // The server or a database is briefly unavailable: the login is probably
        // still fine, so keep the token and try again instead of signing out.
        retry.current = setTimeout(refresh, RETRY_MS);
      }
    }
    setReady(true);
  }, []);

  useEffect(() => { refresh(); return () => clearTimeout(retry.current); }, [refresh]);
  useEffect(() => {                    // api.js saw a 401 for an expired login
    const onSignedOut = () => setUser(null);
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut);
  }, []);

  const signIn = async (path, body) => {
    const { data } = await api(path, { method: 'POST', body });
    setToken(data.token);
    await refresh();
  };
  const signOut = () => { clearTimeout(retry.current); setToken(null); setUser(null); };

  return (
    <AuthContext.Provider value={{ user, ready, signIn, signOut, refresh, setUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
