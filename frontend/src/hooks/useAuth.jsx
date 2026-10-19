import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api, getToken, setToken } from '../services/api';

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
