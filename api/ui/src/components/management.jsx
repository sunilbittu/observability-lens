import { useRef, useState } from 'react';
import { api, qs, dayClock, num, count, plural, rangeWords } from '@/lib/api';
import { useResource, useMutation } from '@/lib/hooks';
import { Textarea } from '@/components/ui/textarea';
import { Button, Input, Select, DataTable, col, PageHead, ResourceState, Notice, Actions, Failure } from './shared';

const request = (path, method, body) => api(path, { method, body });
const formValues = event => { event.preventDefault(); return Object.fromEntries(new FormData(event.currentTarget)); };
const Action = ({ children, ...props }) => <Button type="button" variant="ghost" size="sm" {...props}>{children}</Button>;
function MutationError({ error }) { return error ? <Notice error>{error.message}</Notice> : null; }

const defaultRule = { name: 'service-errors', signal: 'error_spans', service: 'payments', comparator: '>', threshold: 5, window_seconds: 60, cooldown_seconds: 300, for_seconds: 0, group_by: ['service'], webhook_url: 'http://webhook-sink:8080/alerts' };
const defaultTeam = { name: 'payments', description: '', tenant_id: 'payments', services: ['payments'], members: { 'user@example.com': 'operator' } };

export function Alerts({ range, me }) {
  const resource = useResource(async signal => {
    const [history, states] = await Promise.all([api(`/alerts?${qs({ since_minutes: range, limit: 200 })}`, { signal }), api('/alert-states', { signal })]);
    return { history, states };
  }, [range]);
  const { history = [], states = [] } = resource.data || {};
  const labels = { delivered: 'Webhook delivered', failed: 'Webhook failed, retry scheduled', blocked: 'Webhook blocked' };
  return <><PageHead title="Alerts" updated={resource.updated}>{plural(states.filter(row => row.status === 'firing').length, 'active incident')}. History from the last {rangeWords(range)}.</PageHead>
    <ResourceState resource={resource} noun="alert state" />
    {resource.data && <><h2 className="first-section">Current state</h2><DataTable label="Current alert state" rows={states} empty="No rule series evaluated yet." columns={[
      col('rule', 'Rule'), col('series_key', 'Series', row => <code>{row.series_key === '{}' ? 'all' : row.series_key}</code>),
      col('status', 'Status', row => row.status === 'firing' ? <Failure>Firing</Failure> : row.status),
      col('value', 'Value', row => num(row.value), { meta: { className: 'numeric' } }), col('last_evaluated_at', 'Last evaluated', row => dayClock(row.last_evaluated_at)),
    ]} />
      <h2>History</h2><DataTable label="Alert history" rows={history} empty="No alert history in this window." columns={[
        col('timestamp', 'Time', row => <span className="data muted">{dayClock(row.timestamp)}</span>), col('rule', 'Rule'), col('series_key', 'Series', row => <code>{row.series_key === '{}' ? 'all' : row.series_key}</code>),
        col('kind', 'What happened', row => row.kind === 'fired' ? <Failure>Fired</Failure> : row.kind === 'resolved' ? 'Resolved' : <span className={['failed', 'blocked'].includes(row.outcome) ? 'warning' : 'muted'}>{labels[row.outcome] || row.outcome || row.kind}</span>), col('detail', 'Detail', row => <span className="message">{row.detail}</span>),
      ]} />
    </>}
    {['operator', 'admin'].includes(me.role) && <AlertManagement onChange={resource.reload} />}
  </>;
}

function AlertManagement({ onChange }) {
  const resource = useResource(async signal => {
    const [rules, silences, deliveries] = await Promise.all([api('/rules', { signal }), api('/silences', { signal }), api('/outbox', { signal })]);
    return { rules, silences, deliveries };
  }, [], { poll: false });
  const { rules = [], silences = [], deliveries = [] } = resource.data || {};
  const [editing, setEditing] = useState(null), [ruleJson, setRuleJson] = useState(JSON.stringify(defaultRule, null, 2));
  const editorRef = useRef(null), textareaRef = useRef(null);
  const mutation = useMutation(() => { resource.reload(); onChange(); });
  const edit = rule => {
    setEditing(rule.id); setRuleJson(JSON.stringify(rule.config, null, 2));
    editorRef.current.open = true; editorRef.current.scrollIntoView({ block: 'center', behavior: 'auto' }); textareaRef.current.focus();
  };
  const nextHour = new Date(Date.now() + 3600000), localEnd = new Date(nextHour.getTime() - nextHour.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  return <section aria-label="Alert management"><ResourceState resource={resource} noun="alert management" /><MutationError error={mutation.error} />
    {resource.data && <fieldset disabled={mutation.pending} className="management-fields"><legend className="sr-only">Alert management</legend>
      <h2>Rules</h2><DataTable label="Rules" rows={rules} empty="No alert rules. Create one below." columns={[
        col('name', 'Name'), { id: 'signal', accessorFn: row => row.config.signal, header: 'Signal' },
        { id: 'grouping', header: 'Grouping', cell: ({ row }) => (row.original.config.group_by || []).join(', ') || 'one aggregate' },
        col('enabled', 'State', row => row.enabled ? 'enabled' : 'disabled'),
        col('id', 'Actions', row => <Actions><Action onClick={() => edit(row)}>Edit</Action><Action onClick={() => mutation.run(() => request(`/rules/${row.id}`, 'PATCH', { enabled: !row.enabled }))}>{row.enabled ? 'Disable' : 'Enable'}</Action><Action onClick={() => { if (confirm(`Delete ${row.name}?`)) mutation.run(() => request(`/rules/${row.id}`, 'DELETE')); }}>Delete</Action></Actions>, { enableSorting: false }),
      ]} />
      <details className="editor-panel" ref={editorRef}><summary>Create or edit a rule</summary>
        <form onSubmit={event => { event.preventDefault(); mutation.run(async () => { const config = JSON.parse(ruleJson); await request(editing ? `/rules/${editing}` : '/rules', editing ? 'PUT' : 'POST', config); setEditing(null); setRuleJson(JSON.stringify(defaultRule, null, 2)); }); }}>
          <label className="field-label" htmlFor="rule-json">Rule JSON{editing ? ' · editing existing rule' : ' · new rule'}</label><Textarea id="rule-json" ref={textareaRef} rows={16} value={ruleJson} onChange={event => setRuleJson(event.target.value)} spellCheck={false} className="json-editor" />
          <p className="muted editor-hint">Saving a rule resets its incident state.</p><Actions><Button type="submit">{mutation.pending ? 'Saving…' : 'Save rule'}</Button><Action onClick={() => { setEditing(null); setRuleJson(JSON.stringify(defaultRule, null, 2)); editorRef.current.open = false; }}>Cancel</Action></Actions>
        </form>
      </details>
      <h2>Silences</h2><form className="form-grid" onSubmit={event => {
        const fields = formValues(event);
        mutation.run(() => request('/silences', 'POST', { rule_id: fields.rule || null, series_key: fields.series || null, service: fields.service || null, starts_at: new Date().toISOString(), ends_at: new Date(fields.end).toISOString(), comment: fields.reason }));
      }}>
        <label>Rule<Select label="Rule to silence" name="rule"><option value="">All rules</option>{rules.map(rule => <option key={rule.id} value={rule.id}>{rule.name}</option>)}</Select></label>
        <label>Series key<Input name="series" placeholder="Optional" aria-label="Series key" /></label><label>Service<Input name="service" placeholder="Optional" aria-label="Service to silence" /></label>
        <label>Ends<Input name="end" type="datetime-local" required defaultValue={localEnd} aria-label="Silence end" /></label><label>Reason<Input name="reason" required aria-label="Silence reason" /></label><Button type="submit">Silence</Button>
      </form>
      <DataTable label="Silences" rows={silences} empty="No silences." columns={[col('rule', 'Rule', row => row.rule || 'All rules'), col('ends_at', 'Ends', row => dayClock(row.ends_at)), col('comment', 'Reason'), col('id', 'Actions', row => <Action onClick={() => mutation.run(() => request(`/silences/${row.id}`, 'DELETE'))}>Delete</Action>, { enableSorting: false })]} />
      <h2>Notification outbox</h2><DataTable label="Notification outbox" rows={deliveries} empty="No notifications queued." columns={[
        col('created_at', 'Created', row => dayClock(row.created_at)), col('destination', 'Destination', row => <span className="message">{row.destination}</span>), col('status', 'Status'), col('attempts', 'Attempts', row => count(row.attempts), { meta: { className: 'numeric' } }), col('last_error', 'Last error', row => <span className="message">{row.last_error || 'none'}</span>),
      ]} />
    </fieldset>}
  </section>;
}

export function Settings({ me }) {
  if (me.role !== 'admin') return <><PageHead title="Settings">Access is limited to administrators.</PageHead><Notice error>Admin role required.</Notice></>;
  return <AdminSettings me={me} />;
}

function AdminSettings({ me }) {
  const resource = useResource(async signal => {
    const [users, teams, accounts, quotas, audit] = await Promise.all(['/users', '/teams', '/service-accounts', '/quotas', '/audit?limit=100'].map(path => api(path, { signal })));
    return { users, teams, accounts, quotas, audit };
  }, [], { poll: false });
  const mutation = useMutation(resource.reload), [secret, setSecret] = useState(''), [copied, setCopied] = useState(false);
  const [editing, setEditing] = useState(null), [teamJson, setTeamJson] = useState(JSON.stringify(defaultTeam, null, 2));
  const teamRef = useRef(null), teamEditor = useRef(null);
  const { users = [], teams = [], accounts = [], quotas = [], audit = [] } = resource.data || {};
  const showToken = token => { setSecret(token); setCopied(false); };
  const createAccount = event => { const fields = formValues(event); mutation.run(async () => { const account = await request('/service-accounts', 'POST', { name: fields.name, team_id: fields.team || null }); showToken(account.token); }); };
  return <><PageHead title="Settings">Signed in as {me.email}. Role and credential changes are audited.</PageHead>
    <ResourceState resource={resource} noun="administration settings" /><MutationError error={mutation.error} />
    {secret && <section className="secret-notice" aria-label="New service account token"><p role="status">Copy this token now; it will not be shown again.</p><code>{secret}</code><Actions>
      <Button variant="secondary" onClick={() => mutation.run(async () => { await navigator.clipboard.writeText(secret); setCopied(true); })}>{copied ? 'Copied' : 'Copy token'}</Button><Action onClick={() => setSecret('')}>Dismiss</Action>
    </Actions></section>}
    {resource.data && <fieldset disabled={mutation.pending} className="management-fields"><legend className="sr-only">Administration</legend>
      <h2 className="first-section">Users and roles</h2><form className="tools" onSubmit={event => { const fields = formValues(event); mutation.run(() => request(`/users/${encodeURIComponent(fields.email)}`, 'PUT', { role: fields.role })); }}>
        <Input type="email" name="email" required placeholder="user@example.com" aria-label="User email" /><Select label="User role" name="role">{['viewer', 'operator', 'admin'].map(role => <option key={role}>{role}</option>)}</Select><Button type="submit">Set role</Button>
      </form>
      <DataTable label="Users and roles" rows={users} columns={[col('email', 'Email'), col('role', 'Role'), col('updated_at', 'Updated', row => dayClock(row.updated_at))]} />
      <h2>Teams</h2><DataTable label="Teams" rows={teams} empty="No teams yet." columns={[
        col('name', 'Name'), col('tenant_id', 'Tenant'), { id: 'services', header: 'Services', cell: ({ row }) => row.original.services.join(', ') || 'none' },
        { id: 'members', header: 'Members', cell: ({ row }) => <span className="message">{row.original.members.map(member => `${member.email} (${member.role})`).join(', ') || 'none'}</span> },
        col('id', 'Actions', team => <Actions><Action onClick={() => { setEditing(team.id); setTeamJson(JSON.stringify({ name: team.name, description: team.description, tenant_id: team.tenant_id, services: team.services, members: Object.fromEntries(team.members.map(member => [member.email, member.role])) }, null, 2)); teamRef.current.open = true; teamRef.current.scrollIntoView({ block: 'center' }); teamEditor.current.focus(); }}>Edit</Action><Action onClick={() => { if (confirm(`Delete team ${team.name}? Members without other teams may become unrestricted.`)) mutation.run(() => request(`/teams/${team.id}`, 'DELETE')); }}>Delete</Action></Actions>, { enableSorting: false }),
      ]} />
      <details className="editor-panel" ref={teamRef}><summary>Create or edit a team</summary><form onSubmit={event => { event.preventDefault(); mutation.run(async () => { await request(editing ? `/teams/${editing}` : '/teams', editing ? 'PUT' : 'POST', JSON.parse(teamJson)); setEditing(null); setTeamJson(JSON.stringify(defaultTeam, null, 2)); }); }}>
        <label className="field-label" htmlFor="team-json">Team JSON{editing ? ' · editing existing team' : ' · new team'}</label><Textarea id="team-json" ref={teamEditor} className="json-editor" rows={10} value={teamJson} onChange={event => setTeamJson(event.target.value)} spellCheck={false} /><Actions><Button type="submit">Save team</Button><Action onClick={() => { setEditing(null); setTeamJson(JSON.stringify(defaultTeam, null, 2)); teamRef.current.open = false; }}>Cancel</Action></Actions>
      </form></details>
      <h2>Service accounts</h2><form className="tools" onSubmit={createAccount}><Input name="name" required placeholder="service-name" aria-label="Service account name" /><Select name="team" label="Service account team"><option value="">No team</option>{teams.map(team => <option key={team.id} value={team.id}>{team.name}</option>)}</Select><Button type="submit">Create account</Button></form>
      <DataTable label="Service accounts" rows={accounts} columns={[
        col('name', 'Name'), col('team', 'Team', account => account.team || account.team_id || 'none'), col('enabled', 'Status', account => account.enabled ? 'enabled' : 'disabled'), col('last_used_at', 'Last used', account => dayClock(account.last_used_at)),
        col('id', 'Actions', account => <Actions><Action onClick={() => { if (confirm(`Rotate the token for ${account.name}? The existing token will stop working.`)) mutation.run(async () => { const result = await request(`/service-accounts/${account.id}/rotate`, 'POST'); showToken(result.token); }); }}>Rotate</Action><Action disabled={!account.enabled} onClick={() => { if (confirm(`Disable service account ${account.name}?`)) mutation.run(() => request(`/service-accounts/${account.id}`, 'DELETE')); }}>Disable</Action></Actions>, { enableSorting: false }),
      ]} />
      <h2>Tenant quotas</h2><DataTable label="Tenant quotas" rows={quotas} empty="No tenant quotas configured." columns={[
        col('tenant_id', 'Tenant'), { id: 'limits', header: 'Limits', cell: ({ row }) => <QuotaForm quota={row.original} run={mutation.run} /> },
        col('bytes_today', 'Bytes today', row => count(row.bytes_today), { meta: { className: 'numeric' } }), col('active_series', 'Active now', row => count(row.active_series), { meta: { className: 'numeric' } }),
      ]} />
      <h2>Audit log</h2><DataTable label="Audit log" rows={audit} empty="No audited actions yet." columns={[
        col('created_at', 'Time', row => <span className="data muted">{dayClock(row.created_at)}</span>), col('actor', 'Actor'), col('action', 'Action'), { id: 'resource', header: 'Resource', cell: ({ row }) => <code>{row.original.resource_type}/{row.original.resource_id}</code> }, col('detail', 'Detail', row => <code className="message">{JSON.stringify(row.detail)}</code>, { enableSorting: false }),
      ]} />
    </fieldset>}
  </>;
}

function QuotaForm({ quota, run }) {
  return <form className="quota-form" onSubmit={event => {
    const fields = formValues(event);
    run(() => request(`/quotas/${quota.tenant_id}`, 'PUT', { requests_per_minute: Number(fields.rpm), bytes_per_day: Number(fields.bytes), max_metric_series: Number(fields.series) }));
  }}>
    <label>Requests/min<Input type="number" name="rpm" min={0} step={1} required defaultValue={quota.requests_per_minute} aria-label={`Requests per minute for ${quota.tenant_id}`} /></label>
    <label>Bytes/day<Input type="number" name="bytes" min={0} step={1} required defaultValue={quota.bytes_per_day} aria-label={`Bytes per day for ${quota.tenant_id}`} /></label>
    <label>Active series cap<Input type="number" name="series" min={0} step={1} required defaultValue={quota.max_metric_series} aria-label={`Series cap for ${quota.tenant_id}`} /></label><Button variant="secondary" type="submit">Save</Button>
  </form>;
}
