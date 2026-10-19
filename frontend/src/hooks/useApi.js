import { useCallback, useEffect, useState } from 'react';
import { api } from '../services/api';

// Loads `path` whenever it or `params` change. Returns data, timing, error, reload.
// Pass path = null to skip loading.
export function useApi(path, params) {
  const key = JSON.stringify(params || {});
  const [state, setState] = useState({ data: null, ms: null, error: null, loading: !!path });

  const load = useCallback(async () => {
    if (!path) return;
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const { data, ms } = await api(path, { params: JSON.parse(key) });
      setState({ data, ms, error: null, loading: false });
    } catch (error) {
      setState({ data: null, ms: null, error, loading: false });
    }
  }, [path, key]);

  useEffect(() => { load(); }, [load]);
  return { ...state, reload: load };
}
