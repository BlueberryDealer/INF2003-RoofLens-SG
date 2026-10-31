import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api, getToken, setToken, SIGNED_OUT_EVENT } from '../services/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);

  const refresh = useCallback(async () => {
    if (!getToken()) { setUser(null); setReady(true); return; }
    try {
      setUser((await api('/api/me')).data);
    } catch {
      setToken(null);          // expired token, or the account was deleted
      setUser(null);
    }
    setReady(true);
  }, []);

  useEffect(() => { refresh(); }, [refresh]);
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
  const signOut = () => { setToken(null); setUser(null); };

  return (
    <AuthContext.Provider value={{ user, ready, signIn, signOut, refresh, setUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
