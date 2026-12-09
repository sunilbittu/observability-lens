import { useMemo, useState } from 'react';
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from 'recharts';
import { ChartContainer, ChartTooltip, ChartTooltipContent } from '@/components/ui/chart';
import { api, qs, num, count, rangeWords, plural, dayClock, parseTime, serviceColor, go } from '@/lib/api';
import { useResource } from '@/lib/hooks';
import { Button, Select, DataTable, col, PageHead, ResourceState, Notice, Service } from './shared';

// Preserve missing buckets as nulls. Never draw a line across a telemetry outage.
export function chartData(rows, field, stepSeconds) {
  const services = [...new Set(rows.map(row => row.service))].sort();
  const byTime = new Map();
  rows.forEach(row => {
    const time = parseTime(row.bucket).getTime(), index = services.indexOf(row.service);
    if (!byTime.has(time)) byTime.set(time, { time });
    byTime.get(time)[`s${index}`] = row[field] == null ? null : Number(row[field]);
  });
  const points = [...byTime.values()].sort((a, b) => a.time - b.time);
  const expanded = [];
  points.forEach((point, index) => {
    if (index > 0 && point.time - points[index - 1].time > stepSeconds * 2500) expanded.push({ time: points[index - 1].time + stepSeconds * 1000 });
    expanded.push(point);
  });
  return { services, points: expanded };
}

export function Metrics({ range, params }) {
  const selected = params.get('name') || '', requestedStat = params.get('stat') || 'avg';
  const [asTable, setAsTable] = useState(false);
  const step = Math.max(10, Math.round(range * 60 / 120 / 10) * 10);
  const resource = useResource(async signal => {
    const list = await api(`/metrics?${qs({ since_minutes: range })}`, { signal });
    const chartable = list.filter(metric => metric.chartable).sort((a, b) => a.name.localeCompare(b.name));
    const metric = chartable.find(metric => metric.name === selected) || chartable[0];
    if (!metric) return { list, chartable, metric: null, rows: [] };
    const kind = metric.type === 'histogram' ? 'histogram' : 'gauge';
    const rows = await api(`/metrics/${kind}?${qs({ name: metric.name, since_minutes: range, step_seconds: step })}`, { signal });
    return { list, chartable, metric, rows };
  }, [range, selected]);
  const { chartable = [], list = [], metric, rows = [] } = resource.data || {};
  const histogram = metric?.type === 'histogram', stat = histogram && ['avg', 'p50', 'p90', 'p95', 'p99'].includes(requestedStat) ? requestedStat : 'avg';
  const { services, points } = useMemo(() => chartData(rows, stat, Math.max(step, range > 10080 ? 3600 : step)), [rows, stat, step, range]);
  const config = Object.fromEntries(services.map((name, index) => [`s${index}`, { label: name }]));
  const columns = histogram ? ['avg', 'p50', 'p90', 'p95', 'p99', 'count'] : ['avg', 'min', 'max'];
  return <><PageHead title="Metrics" updated={resource.updated}>{resource.data ? `${plural(chartable.length, 'chartable metric')} in the last ${rangeWords(range)}.` : `Last ${rangeWords(range)}.`}</PageHead>
    <ResourceState resource={resource} noun="metrics" />
    {resource.data && <><div className="metric-picker"><label htmlFor="metric-picker">Metric</label><Select id="metric-picker" label="Metric" value={metric?.name || ''} onChange={event => go('metrics', { name: event.target.value })}>
      {!chartable.length && <option value="">No chartable metrics</option>}
      <optgroup label="Chartable metrics">{chartable.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}</optgroup>
      {list.some(item => !item.chartable) && <optgroup label="Counters stored, not chartable yet">{list.filter(item => !item.chartable).map(item => <option disabled key={item.name}>{item.name}</option>)}</optgroup>}
    </Select></div><div className="metrics-layout"><aside className="metric-names" aria-label="Metric selection">
      {chartable.map(item => <button key={item.name} type="button" aria-pressed={item.name === metric?.name} title={item.type} onClick={() => go('metrics', { name: item.name })}>{item.name}</button>)}
      {list.some(metric => !metric.chartable) && <div className="counters"><p>Counters stored, not chartable yet</p>{list.filter(metric => !metric.chartable).map(metric => <span key={metric.name}>{metric.name}</span>)}</div>}
    </aside><section className="metric-panel" aria-label="Metric values">
      {!metric ? <Notice>No gauge or histogram metrics in the last {rangeWords(range)}.</Notice> : <>
        <div className="chart-heading"><h2>{metric.name}</h2><Button variant="ghost" size="sm" aria-pressed={asTable} onClick={() => setAsTable(value => !value)}>{asTable ? 'Show chart' : 'Show as table'}</Button></div>
        {histogram && <div className="stat-switch" role="group" aria-label="Histogram statistic">{['avg', 'p50', 'p90', 'p95', 'p99'].map(value => <Button variant="ghost" size="sm" key={value} aria-pressed={stat === value} onClick={() => go('metrics', { name: metric.name, stat: value })}>{value === 'avg' ? 'Average' : value.toUpperCase()}</Button>)}</div>}
        <p className="chart-description">{stat === 'avg' ? 'Average' : stat.toUpperCase()} per service · {range > 10080 ? Math.max(3600, step) : step} second buckets{histogram ? ' · Percentiles estimated from histogram buckets' : ''}.</p>
        {!rows.length ? <Notice>No data points in this window.</Notice> : asTable ? <DataTable label={`${metric.name} values`} rows={rows.slice().reverse().slice(0, 300)} columns={[
          col('bucket', 'Time', row => <span className="data muted">{dayClock(row.bucket)}</span>), col('service', 'Service', row => <Service name={row.service} />),
          ...columns.map(column => col(column, column === 'count' ? 'Count' : column.toUpperCase(), row => column === 'count' ? count(row[column]) : num(row[column]), { meta: { className: 'numeric' } })),
        ]} /> : <>
          <ChartContainer config={config} className="metric-chart" role="group" aria-label={`${metric.name}, ${stat} by service. Focus the chart and use the arrow keys to read values.`}>
            <LineChart accessibilityLayer data={points} margin={{ top: 12, right: 16, left: 4, bottom: 10 }}>
              <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
              <XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} tickFormatter={value => new Date(value).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })} minTickGap={35} axisLine={false} tickLine={false} tickMargin={12} />
              <YAxis domain={['auto', 'auto']} tickFormatter={num} width={56} axisLine={false} tickLine={false} tickMargin={8} />
              <ChartTooltip isAnimationActive={false} cursor={{ stroke: 'var(--ink-3)', strokeWidth: 1 }} content={<ChartTooltipContent className="chart-tooltip" labelFormatter={(_, payload) => payload?.[0] ? dayClock(new Date(payload[0].payload.time).toISOString()) : ''} />} />
              {services.map((name, index) => <Line key={name} name={`s${index}`} dataKey={`s${index}`} type="linear" stroke={serviceColor(name)} strokeWidth={2} dot={points.length <= 1 ? { r: 3 } : false} activeDot={{ r: 4, stroke: 'var(--panel)', strokeWidth: 2 }} connectNulls={false} isAnimationActive={false} />)}
            </LineChart>
          </ChartContainer>
          <div className="legend">{services.map(name => <Service key={name} name={name} />)}</div>
          <p className="chart-help">Use the arrow keys on the chart to read values, or switch to the table.</p>
        </>}
      </>}
    </section></div></>}
  </>;
}
