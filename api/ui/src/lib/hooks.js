import { useCallback, useEffect, useRef, useState } from 'react';
import { api, SignedOut } from './api';

export function useResource(load, deps = [], { poll = true } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: true, updated: null });
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(n => n + 1), []);
  const loader = useRef(load); loader.current = load;
  useEffect(() => {
    const controller = new AbortController();
    let busy = false;
    setState({ data: null, error: null, loading: true, updated: null });
    const run = async () => {
      if (busy || controller.signal.aborted) return;
      busy = true;
      try {
        const data = await loader.current(controller.signal);
        if (!controller.signal.aborted) setState({ data, loading: false, error: null, updated: Date.now() });
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof SignedOut) window.dispatchEvent(new Event('tracemelt:signed-out'));
        setState(previous => ({ ...previous, loading: false, error }));
      } finally { busy = false; }
    };
    run();
    const interval = poll ? setInterval(() => { if (!document.hidden) run(); }, 10000) : null;
    return () => { controller.abort(); clearInterval(interval); };
    // Callers explicitly declare the request identity in deps.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, revision, poll]);
  return { ...state, reload };
}

export function useServices() {
  return useResource(async signal => {
    const rows = await api('/services?since_minutes=1440', { signal });
    return rows;
  }, [], { poll: false });
}

export function useMutation(after) {
  const [error, setError] = useState(null), [pending, setPending] = useState(false);
  const active = useRef(false);
  const run = async action => {
    if (active.current) return;
    active.current = true; setPending(true); setError(null);
    try { const result = await action(); await after?.(result); return result; }
    catch (err) {
      setError(err);
      if (err instanceof SignedOut) window.dispatchEvent(new Event('tracemelt:signed-out'));
    } finally { active.current = false; setPending(false); }
  };
  return { run, error, pending, clearError: () => setError(null) };
}
