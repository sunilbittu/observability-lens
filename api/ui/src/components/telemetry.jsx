import { Fragment, useRef, useState } from 'react';
import { api, qs, rangeWords, plural, count, num, dur, dayClock, orderSpans, serviceColor, primeColors, href, go } from '@/lib/api';
import { useResource, useServices } from '@/lib/hooks';
import { Button, Input, DataTable, col, PageHead, ResourceState, Notice, Service, ServiceSelect, TraceTable, LogTable, Failure, Summary, Attributes, Mark } from './shared';

export function Overview({ range }) {
  const resource = useResource(async signal => {
    const [services, failed] = await Promise.all([api(`/services?${qs({ since_minutes: range })}`, { signal }), api(`/traces?${qs({ since_minutes: range, errors_only: true, limit: 8 })}`, { signal })]);
    primeColors(services); return { services, failed };
  }, [range]);
  const { services = [], failed = [] } = resource.data || {};
  const total = services.reduce((sum, row) => sum + Number(row.spans), 0), bad = services.reduce((sum, row) => sum + Number(row.error_spans), 0);
  const maxRate = Math.max(...services.map(row => row.error_spans / row.spans), 0.05);
  return <><PageHead title={services.length ? <>{plural(services.length, 'service')}, {plural(total, 'span')}, {bad ? <span className="error">{count(bad)} failed.</span> : 'none failed.'}</> : 'Overview'} updated={resource.updated}>Last {rangeWords(range)}.</PageHead>
    <ResourceState resource={resource} noun="service health" />
    {resource.data && (services.length ? <>
      <DataTable label="Service health" rows={services} columns={[
        col('service', 'Service', row => <a className="row-link" href={href('traces', { service: row.service })}><Service name={row.service} /></a>),
        col('spans', 'Spans', row => count(row.spans), { meta: { className: 'numeric' } }),
        col('error_spans', 'Failed', row => <span className={row.error_spans > 0 ? 'error' : 'muted'}>{count(row.error_spans)}</span>, { meta: { className: 'numeric' } }),
        { id: 'rate', accessorFn: row => row.error_spans / row.spans, header: 'Failure rate', cell: ({ row: { original: row } }) => <div className="meter"><span>{(row.error_spans / row.spans * 100).toFixed(1)}%</span><div className="track" title={`Full bar: ${(maxRate * 100).toFixed(1)}%`}><i style={{ width: `${row.error_spans / row.spans / maxRate * 100}%` }} /></div></div> },
      ]} />
      <h2>{failed.length ? 'Latest failed traces' : 'No failed traces in this window'}</h2>{failed.length > 0 && <TraceTable rows={failed} />}
    </> : <Notice>No spans in the last {rangeWords(range)}. Send OTLP to the collector, or start the demo workload.</Notice>)}
  </>;
}

export function Traces({ range, params }) {
  const service = params.get('service') || '', errors = params.get('errors') === '1';
  const services = useServices();
  const resource = useResource(signal => api(`/traces?${qs({ since_minutes: range, limit: 100, service, errors_only: errors })}`, { signal }), [range, service, errors]);
  return <><PageHead title="Traces" updated={resource.updated}>{resource.data ? `${plural(resource.data.length, 'trace')} in the last ${rangeWords(range)}, newest first.` : `Last ${rangeWords(range)}.`}</PageHead>
    <div className="tools"><ServiceSelect services={services.data} value={service} onChange={value => go('traces', { service: value, errors: errors ? '1' : '' })} />
      <label className="check"><input type="checkbox" checked={errors} onChange={event => go('traces', { service, errors: event.target.checked ? '1' : '' })} />Failed only</label></div>
    <ResourceState resource={resource} noun="traces" />{resource.data && (resource.data.length ? <TraceTable rows={resource.data} /> : <Notice>No {errors ? 'failed ' : ''}traces{service ? ` for ${service}` : ''} in the last {rangeWords(range)}.</Notice>)}
  </>;
}

export function Logs({ range, params, events = false }) {
  const service = params.get('service') || '', q = params.get('q') || '', route = events ? 'events' : 'logs';
  const [draft, setDraft] = useState(q), services = useServices();
  const resource = useResource(signal => api(`/${route}?${qs({ since_minutes: range, limit: 200, service, q: events ? '' : q })}`, { signal }), [range, service, q, events]);
  return <><PageHead title={events ? 'Events' : 'Logs'} updated={resource.updated}>{resource.data ? `${resource.data.length === 200 ? 'Latest 200' : count(resource.data.length)} ${events ? 'events' : 'records'} in the last ${rangeWords(range)}${q ? ` matching “${q}”` : ''}.` : `Last ${rangeWords(range)}.`}</PageHead>
    <form className="tools" onSubmit={event => { event.preventDefault(); go(route, { service, q: draft.trim() }); }}>
      {!events && <><Input type="search" name="q" maxLength={200} value={draft} onChange={event => setDraft(event.target.value)} placeholder="Text in the message" aria-label="Search log messages" /><Button type="submit" variant="secondary">Search</Button></>}
      <ServiceSelect services={services.data} value={service} onChange={value => go(route, { service: value, q: events ? '' : draft.trim() })} />
    </form>
    <ResourceState resource={resource} noun={route} />
    {resource.data && (!resource.data.length ? <Notice>No {events ? 'events' : 'log records'} in this window.{events && ' An event is a log record with tracemelt.event set to true.'}</Notice> : !events ? <LogTable rows={resource.data} /> : <DataTable label="Events" rows={resource.data} columns={[
      col('timestamp', 'Time', row => <span className="data muted">{dayClock(row.timestamp)}</span>),
      { id: 'event', accessorFn: row => row.attributes?.['event.name'] || row.body, header: 'Event' },
      col('service', 'Service', row => <Service name={row.service} />),
      col('attributes', 'Attributes', row => <Summary attributes={row.attributes} skip={['tracemelt.event', 'event.name']} />, { enableSorting: false }),
      col('trace_id', 'Trace', row => row.trace_id ? <a className="jump" href={href(`trace/${row.trace_id}`)}>Open trace</a> : 'No trace', { enableSorting: false }),
    ]} />)}
  </>;
}

export function Trace({ id }) {
  const resource = useResource(async signal => {
    const [spans, logs] = await Promise.all([api(`/traces/${id}`, { signal }), api(`/logs?${qs({ trace_id: id, since_minutes: 10080, limit: 200 })}`, { signal })]);
    return { spans: orderSpans(spans), logs };
  }, [id], { poll: false });
  const [open, setOpen] = useState(null), [cursor, setCursor] = useState(null), rowsRef = useRef(null);
  const spans = resource.data?.spans || [], root = spans[0];
  const start = Math.min(...spans.map(span => span.t0)), total = Math.max(...spans.map(span => span.t0 + span.d)) - start || 1;
  const services = [...new Set(spans.map(span => span.service))], bad = spans.filter(span => span.is_error).length;
  return <><a className="back-link" href="#/traces">Back to traces</a><ResourceState resource={resource} noun="trace" />
    {resource.error && <p className="muted">The trace may be older than the retention period.</p>}
    {resource.data && (!root ? <Notice>No spans available for this trace.</Notice> : <>
      <PageHead title={root.name}>Started {dayClock(root.started_at)}</PageHead>
      <div className="trace-meta"><span>Took <strong>{dur(total)}</strong></span><span>{plural(spans.length, 'span')} across {plural(services.length, 'service')}</span>{bad > 0 && <Failure>{plural(bad, 'span')} failed</Failure>}<span className="trace-id">Trace <code>{id}</code></span></div>
      <div className="waterfall-scroll"><div className="waterfall">
        <div className="wf-axis"><span>Span</span><span>Duration</span><div className="wf-scale">{[0, .25, .5, .75, 1].map(value => <span key={value} style={{ left: `${value * 100}%` }}>{value === 0 ? '0' : dur(total * value)}</span>)}{cursor !== null && <span className="wf-at" style={{ left: `${cursor * 100}%` }}>{dur(cursor * total)}</span>}</div></div>
        <div className="wf-rows" ref={rowsRef} onPointerLeave={() => setCursor(null)} onPointerMove={event => {
          const lane = event.target.closest('.wf-lane');
          if (!lane) return setCursor(null);
          const box = lane.getBoundingClientRect(); setCursor(Math.min(1, Math.max(0, (event.clientX - box.left) / box.width)));
        }}>{spans.map(span => <Fragment key={span.span_id}>
          <button type="button" className="wf-row" aria-expanded={open === span.span_id} aria-controls={`span-${span.span_id}`} onClick={() => setOpen(open === span.span_id ? null : span.span_id)} aria-label={`${span.name}, ${span.service}, ${dur(span.d)}${span.is_error ? ', failed' : ''}`}>
            <span className="wf-name" style={{ paddingLeft: `${8 + Math.min(span.depth, 8) * 14}px` }}><i style={{ background: serviceColor(span.service) }} /><span title={`${span.service}: ${span.name}`}>{span.name}</span>{Boolean(span.is_error) && <Mark />}</span>
            <span className="wf-duration">{dur(span.d)}</span><span className="wf-lane"><span className={`wf-bar ${span.is_error ? 'bad' : ''}`} style={{ left: `${(span.t0 - start) / total * 100}%`, width: `${Math.max(.15, span.d / total * 100)}%`, background: serviceColor(span.service) }} />{cursor !== null && <span className="wf-cursor" style={{ left: `${cursor * 100}%` }} />}</span>
          </button>
          {open === span.span_id && <div id={`span-${span.span_id}`} className="wf-detail"><p>{span.service}, {String(span.kind).replace(/^SPAN_KIND_/i, '').toLowerCase()} span, started {dur(span.t0 - start)} into the trace.</p>{Boolean(span.is_error) && <p className="error">{span.status_message || 'This span failed.'}</p>}<Attributes values={{ ...span.attributes, span_id: span.span_id }} /></div>}
        </Fragment>)}</div>
      </div></div>
      <div className="legend">{services.map(name => <Service key={name} name={name} />)}</div>
      <h2>{resource.data.logs.length ? `${plural(resource.data.logs.length, 'log record')} from this trace` : 'No log records carry this trace id'}</h2>
      {resource.data.logs.length > 0 && <LogTable rows={resource.data.logs.slice().reverse()} withJump={false} />}
    </>)}
  </>;
}
