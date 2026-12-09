import { useEffect, useState } from 'react';
import { flexRender, getCoreRowModel, getSortedRowModel, useReactTable } from '@tanstack/react-table';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { dayClock, dur, count, serviceColor, href } from '@/lib/api';

export { Button, Input };
export const col = (key, title, render, options = {}) => ({ accessorKey: key, header: title, ...(render ? { cell: ({ row }) => render(row.original) } : {}), ...options });

export function DataTable({ rows = [], columns, label, empty = 'No records in this window.' }) {
  const [sorting, setSorting] = useState([]);
  const table = useReactTable({ data: rows, columns, defaultColumn: { sortDescFirst: false }, state: { sorting }, onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(), getSortedRowModel: getSortedRowModel() });
  return <Table className="data-table" aria-label={label}>
    <TableHeader>{table.getHeaderGroups().map(group => <TableRow key={group.id}>
      {group.headers.map(header => <TableHead key={header.id} className={header.column.columnDef.meta?.className}
        aria-sort={header.column.getIsSorted() === 'asc' ? 'ascending' : header.column.getIsSorted() === 'desc' ? 'descending' : undefined}>
        {header.isPlaceholder ? null : header.column.getCanSort()
          ? <button type="button" className="sort" onClick={header.column.getToggleSortingHandler()} aria-label={`Sort by ${header.column.columnDef.header}`}>
              {flexRender(header.column.columnDef.header, header.getContext())}<SortMark direction={header.column.getIsSorted()} />
            </button>
          : flexRender(header.column.columnDef.header, header.getContext())}
      </TableHead>)}
    </TableRow>)}</TableHeader>
    <TableBody>{table.getRowModel().rows.length ? table.getRowModel().rows.map(row => <TableRow key={row.id}>
      {row.getVisibleCells().map(cell => <TableCell key={cell.id} className={cell.column.columnDef.meta?.className}>
        {flexRender(cell.column.columnDef.cell, cell.getContext())}
      </TableCell>)}
    </TableRow>) : <TableRow><TableCell colSpan={columns.length} className="empty-cell">{empty}</TableCell></TableRow>}</TableBody>
  </Table>;
}

function SortMark({ direction }) {
  return <svg className={`sort-mark ${direction ? 'sorted' : ''}`} width="10" height="14" viewBox="0 0 10 14" aria-hidden="true">
    <path d={direction === 'desc' ? 'M2 5 5 8 8 5' : 'M2 8 5 5 8 8'} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

export function Mark({ warning = false }) {
  return <svg width="13" height="13" viewBox="0 0 12 12" aria-hidden="true">{warning
    ? <path fill="currentColor" fillRule="evenodd" d="M6 1.2 11.2 10.6H.8ZM5.3 4.6v3h1.4v-3Zm0 3.8v1.2h1.4V8.4Z" />
    : <><path fill="currentColor" d="M6 .6 10 6.2a4.3 4.3 0 0 1-3.3 5.1L7.6 8 4.9 6.6 6.3 4 4.2 3.1Z" /><path fill="currentColor" d="M3.4 4.3 4.9 5 3.5 7.2l2.6 1.4-.8 2.7A4.3 4.3 0 0 1 2 6.2Z" /></>}</svg>;
}
export function Service({ name }) { return <span className="svc"><i style={{ background: serviceColor(name) }} />{name || 'unknown'}</span>; }
export function Failure({ children }) { return <span className="failed"><Mark />{children}</span>; }
export function Severity({ level }) {
  const text = (level || 'none').toUpperCase(), bad = ['ERROR', 'FATAL'].includes(text), warning = text === 'WARN';
  return <span className={`severity ${bad ? 'failed' : warning ? 'warning' : 'muted'}`}>{(bad || warning) && <Mark warning={warning} />}{text}</span>;
}
export function Summary({ attributes, skip = [] }) {
  return <span className="kv">{Object.keys(attributes || {}).filter(key => !skip.includes(key)).sort().map(key =>
    <span key={key}><span className="muted">{key}=</span>{String(attributes[key])}{' '}</span>)}</span>;
}
export function Attributes({ values }) {
  const keys = Object.keys(values || {}).sort();
  return keys.length ? <dl className="attrs">{keys.map(key => <div key={key}><dt>{key}</dt><dd>{String(values[key])}</dd></div>)}</dl> : <p className="muted">No attributes.</p>;
}
export function Select({ label, children, ...props }) {
  return <select aria-label={label} className="select" {...props}>{children}</select>;
}
export function ServiceSelect({ services, value, onChange }) {
  const names = [...new Set([...(services || []).map(row => row.service), ...(value ? [value] : [])])];
  return <Select label="Service" name="service" value={value} onChange={event => onChange(event.target.value)}>
    <option value="">All services</option>{names.map(name => <option key={name} value={name}>{name}</option>)}
  </Select>;
}
export function Notice({ children, error = false }) { return <p className={`notice ${error ? 'error' : ''}`} role={error ? 'alert' : 'status'}>{children}</p>; }
export function ResourceState({ resource, noun = 'records' }) {
  if (resource.error) return <div className="request-error"><Notice error>Could not load {noun}: {resource.error.message}</Notice><Button variant="secondary" onClick={resource.reload}>Retry</Button></div>;
  if (resource.loading) return <Notice>Loading {noun}…</Notice>;
  return null;
}
export function Updated({ at }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  return at ? <span className="freshness">Updated {Math.max(0, Math.round((now - at) / 1000))}s ago</span> : null;
}
export function PageHead({ title, children, updated }) {
  return <div className="page-head"><h1>{title}</h1><div className="sub"><span>{children}</span><Updated at={updated} /></div></div>;
}
export function Actions({ children }) { return <div className="actions">{children}</div>; }
export function TraceTable({ rows }) {
  const longest = Math.max(...rows.map(row => Number(row.duration_ns)), 1);
  return <DataTable rows={rows} label="Traces" columns={[
    col('started_at', 'Started', row => <span className="data muted">{dayClock(row.started_at)}</span>),
    col('first_span', 'Entry span', row => <a className="row-link" href={href(`trace/${row.trace_id}`)}>{row.first_span}</a>),
    col('first_service', 'Service', row => <Service name={row.first_service} />),
    col('duration_ns', 'Duration', row => <div className={`duration ${row.error_spans > 0 ? 'bad' : ''}`}><span>{dur(row.duration_ns)}</span><div className="track"><i style={{ width: `${Math.max(2, row.duration_ns / longest * 100)}%` }} /></div></div>),
    col('spans', 'Spans', row => count(row.spans), { meta: { className: 'numeric' } }),
    col('error_spans', 'Outcome', row => row.error_spans > 0 ? <Failure>{count(row.error_spans)} failed</Failure> : <span className="muted">ok</span>),
  ]} />;
}
export function LogTable({ rows, withJump = true }) {
  return <DataTable rows={rows} label="Log records" columns={[
    col('timestamp', 'Time', row => <span className="data muted">{dayClock(row.timestamp)}</span>),
    col('severity', 'Level', row => <Severity level={row.severity} />),
    col('service', 'Service', row => <Service name={row.service} />),
    col('body', 'Message', row => <div className="message">{row.body}{Object.keys(row.attributes || {}).length > 0 && <div><Summary attributes={row.attributes} /></div>}</div>),
    ...(withJump ? [col('trace_id', 'Trace', row => row.trace_id ? <a className="jump" href={href(`trace/${row.trace_id}`)}>Open trace</a> : <span className="muted">No trace</span>, { enableSorting: false })] : []),
  ]} />;
}
