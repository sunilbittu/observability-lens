import { Component, lazy, Suspense, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { api, href, primeColors, RANGES, routeFromHash, SignedOut } from '@/lib/api';
import { Button, Input, Notice } from '@/components/shared';
import { Overview, Traces, Logs, Trace } from '@/components/telemetry';
import { Alerts, Settings } from '@/components/management';

const views = ['overview', 'traces', 'logs', 'metrics', 'events', 'alerts', 'settings'];
const Metrics = lazy(() => import('@/components/metrics').then(module => ({ default: module.Metrics })));
const titleCase = value => value[0].toUpperCase() + value.slice(1);
function readRange() {
  try { const saved = Number(localStorage.getItem('tracemelt.range')); return RANGES.some(([, value]) => value === saved) ? saved : 60; } catch { return 60; }
}

export default function App() {
  const [route, setRoute] = useState(routeFromHash), [range, setRange] = useState(readRange);
  const [auth, setAuth] = useState({ loading: true, me: null, oidc: null, error: null });
  const main = useRef(null), initialRoute = useRef(true);
  const start = async () => {
    let oidc = null;
    try {
      const mode = await api('/auth-mode'); oidc = !!mode.oidc;
      const me = await api('/session');
      setAuth({ loading: false, me, oidc, error: null });
      api('/services?since_minutes=1440').then(primeColors).catch(() => {});
    } catch (error) { setAuth({ loading: false, me: null, oidc, error: error instanceof SignedOut ? null : error }); }
  };
  useEffect(() => { start(); }, []);
  useEffect(() => {
    const update = () => setRoute(routeFromHash());
    const signedOut = () => setAuth(previous => ({ ...previous, me: null, loading: false, error: null }));
    addEventListener('hashchange', update); addEventListener('tracemelt:navigate', update); addEventListener('tracemelt:signed-out', signedOut);
    return () => { removeEventListener('hashchange', update); removeEventListener('tracemelt:navigate', update); removeEventListener('tracemelt:signed-out', signedOut); };
  }, []);
  useEffect(() => {
    if (!auth.loading && !auth.me && auth.oidc && !auth.error) location.assign(`/oauth2/start?rd=${encodeURIComponent(location.pathname + location.hash)}`);
  }, [auth]);
  const active = route.name === 'trace' ? 'traces' : views.includes(route.name) ? route.name : 'overview';
  useEffect(() => {
    document.title = `${titleCase(active)} · tracemelt`;
    if (!initialRoute.current) main.current?.focus({ preventScroll: true });
    initialRoute.current = false;
  }, [active]);
  const changeRange = value => { setRange(value); try { localStorage.setItem('tracemelt.range', String(value)); } catch { /* session-only preference */ } };
  const signOut = async () => {
    if (auth.oidc) return location.assign('/oauth2/sign_out');
    try { await api('/session', { method: 'DELETE' }); setAuth(previous => ({ ...previous, me: null })); }
    catch (error) { if (error instanceof SignedOut) setAuth(previous => ({ ...previous, me: null })); else setAuth(previous => ({ ...previous, error })); }
  };
  if (auth.loading) return <main className="boot"><div className="wordmark">tracemelt</div><Notice>Connecting to your stack…</Notice></main>;
  if (!auth.me) return auth.oidc && !auth.error ? <main className="boot"><Notice>Opening secure sign-in…</Notice></main> : auth.error && auth.oidc === null ? <main className="boot"><div className="wordmark">tracemelt</div><Notice error>Could not connect: {auth.error.message}</Notice><Button onClick={start}>Retry connection</Button></main> : <SignIn error={auth.error} onSuccess={start} />;
  let page;
  if (route.name === 'trace') page = /^[0-9a-f]{32}$/.test(route.id || '') ? <Trace id={route.id} /> : <><h1>Trace not available</h1><Notice error>The trace ID is invalid.</Notice><a href="#/traces">Back to traces</a></>;
  else if (route.name === 'traces') page = <Traces range={range} params={route.params} />;
  else if (route.name === 'logs' || route.name === 'events') page = <Logs key={`${route.name}:${route.params.get('q') || ''}`} range={range} params={route.params} events={route.name === 'events'} />;
  else if (route.name === 'metrics') page = <Metrics range={range} params={route.params} />;
  else if (route.name === 'alerts') page = <Alerts range={range} me={auth.me} />;
  else if (route.name === 'settings') page = <Settings me={auth.me} />;
  else page = <Overview range={range} />;
  return <><a className="skip-link" href="#main" onClick={event => { event.preventDefault(); main.current?.focus(); }}>Skip to content</a>
    <header className="topbar"><div className="glass-nav">
      <a className="wordmark" href="#/overview" aria-label="tracemelt, overview">tracemelt</a>
      <Navigation active={active} admin={auth.me.role === 'admin'} />
      <div className="nav-utilities"><div className="range" role="group" aria-label="Time range">{RANGES.map(([label, value]) => <button key={value} type="button" aria-pressed={range === value} title={`Last ${label}`} onClick={() => changeRange(value)}>{label}</button>)}</div>
        <Button variant="ghost" className="signout" onClick={signOut}>Sign out</Button>
      </div>
    </div></header>
    <main id="main" tabIndex={-1} ref={main}>{auth.error && <Notice error>{auth.error.message}</Notice>}<ErrorBoundary key={route.name + (route.id || '')}><Suspense fallback={<Notice>Loading view…</Notice>}>{page}</Suspense></ErrorBoundary></main>
  </>;
}

function Navigation({ active, admin }) {
  const nav = useRef(null), [indicator, setIndicator] = useState({ width: 0, left: 0 });
  useLayoutEffect(() => {
    const measure = () => { const link = nav.current?.querySelector('[aria-current="page"]'); if (link) setIndicator({ width: link.offsetWidth, left: link.offsetLeft }); };
    measure(); const observer = new ResizeObserver(measure); observer.observe(nav.current);
    document.fonts?.ready.then(measure);
    return () => observer.disconnect();
  }, [active, admin]);
  return <nav ref={nav} className="navigation" aria-label="Views"><span aria-hidden="true" className="nav-selection" style={{ width: indicator.width, transform: `translateX(${indicator.left}px)` }} />
    {views.filter(view => view !== 'settings' || admin).map(view => <a key={view} href={href(view)} aria-current={view === active ? 'page' : undefined}>{titleCase(view)}</a>)}
  </nav>;
}

function SignIn({ error, onSuccess }) {
  const [message, setMessage] = useState(error?.message || ''), [pending, setPending] = useState(false);
  return <main className="signin"><form onSubmit={async event => {
    event.preventDefault(); const form = event.currentTarget, token = new FormData(form).get('token').trim();
    setMessage(''); setPending(true);
    try { await api('/session', { method: 'POST', body: { token } }); form.reset(); await onSuccess(); }
    catch (err) { setMessage(err instanceof SignedOut ? 'That token was not accepted.' : err.message); }
    finally { setPending(false); }
  }}><h1 className="wordmark">tracemelt</h1><p>Sign in with the API token configured for this stack.</p><label htmlFor="api-token">API token</label><Input id="api-token" name="token" type="password" autoComplete="current-password" required autoFocus /><Button type="submit" disabled={pending}>{pending ? 'Signing in…' : 'Sign in'}</Button>{message && <Notice error>{message}</Notice>}</form></main>;
}

class ErrorBoundary extends Component {
  state = { error: null };
  static getDerivedStateFromError(error) { return { error }; }
  render() {
    if (this.state.error) return <section><h1>This view could not be displayed</h1><Notice error>An unexpected error occurred. Try reloading this view.</Notice><Button onClick={() => this.setState({ error: null })}>Try again</Button></section>;
    return this.props.children;
  }
}
