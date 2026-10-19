import { useState } from 'react';
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useApi } from '../hooks/useApi';
import { friendly } from '../services/api';
import { CHART, Problem, flatLabel, money, shortMoney, title } from './ui';

// Drill-down order: clicking a bar fixes that value and breaks down by the next level.
const ORDER = ['region', 'town', 'flat_type', 'year'];
const NAME = { region: 'Region', town: 'Town', flat_type: 'Flat type', year: 'Year' };
const label = (dim, v) => (dim === 'flat_type' ? flatLabel(v) : dim === 'year' ? String(v) : title(v));

const nextBy = (filters) => ORDER.find((d) => filters[d] === undefined && !(d === 'region' && filters.town));

export default function MarketExplorer() {
  const dims = useApi('/api/insights/dimensions');
  const [filters, setFilters] = useState({});
  const [by, setBy] = useState('region');
  const q = useApi('/api/insights/market', { ...filters, by });
  const d = q.data;

  const drill = (key) => {
    const f = { ...filters, [by]: key };
    if (by === 'town') {
      const region = dims.data?.regions.find((r) => r.towns.includes(key))?.region;
      if (region) f.region = region;
    }
    const nb = nextBy(f);
    if (!nb) return;                      // the most detailed level: nothing further down
    setFilters(f);
    setBy(nb);
  };
  // Roll up the LOCATION hierarchy (the breadcrumb): back to a region, or to all
  // of Singapore. Flat type and year stay as chosen in their own filters.
  const rollUp = (dim) => {
    const f = { ...filters };
    if (dim === 'town') delete f.town;                 // back to the region
    else { delete f.town; delete f.region; }           // back to all of Singapore
    setFilters(f);
    setBy(dim === 'town' ? 'town' : 'region');
  };
  const slice = (dim, value) => {
    const f = { ...filters };
    if (value === '') delete f[dim]; else f[dim] = dim === 'year' ? Number(value) : value;
    setFilters(f);
    if (f[by] !== undefined) setBy(nextBy(f) || 'year');
  };

  const crumbs = ['region', 'town'].filter((k) => filters[k] !== undefined);
  const choices = ORDER.filter((k) => filters[k] === undefined && !(k === 'region' && filters.town));
  // Draw what the response is about (d.by), not what was just clicked: while the
  // next answer loads, the previous rows are still on screen.
  const shown = d?.by;
  const rows = d?.rows || [];
  const canDrill = !q.loading && shown !== undefined && nextBy({ ...d.filters, [shown]: 'x' }) !== undefined;
  const chartRows = shown === 'year' ? rows : [...rows].sort((a, b) => b.median_price - a.median_price);

  return (
    <section className="panel explorer" aria-labelledby="explorer-title">
      <div className="panel-head">
        <h1 className="page-title" id="explorer-title">Explore resale prices</h1>
      </div>

      <nav className="crumbs" aria-label="Location">
        <button type="button" className="link" onClick={() => rollUp(null)} aria-current={crumbs.length === 0 ? 'page' : undefined}>All of Singapore</button>
        {crumbs.map((k) => (
          <span key={k}>
            <span aria-hidden="true">›</span>
            <button type="button" className="link" onClick={() => rollUp(ORDER[ORDER.indexOf(k) + 1])}
                    aria-current={k === crumbs[crumbs.length - 1] ? 'page' : undefined}>{label(k, filters[k])}</button>
          </span>
        ))}
      </nav>

      <div className="explorer-controls">
        <label className="inline-label">Flat type
          <select value={filters.flat_type ?? ''} onChange={(e) => slice('flat_type', e.target.value)}>
            <option value="">All</option>
            {(dims.data?.flat_types || []).map((t) => <option key={t} value={t}>{flatLabel(t)}</option>)}
          </select>
        </label>
        <label className="inline-label">Year
          <select value={filters.year ?? ''} onChange={(e) => slice('year', e.target.value)}>
            <option value="">All years</option>
            {[...(dims.data?.years || [])].reverse().map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </label>
        <div className="segmented" role="group" aria-label="Break down by">
          <span>Break down by</span>
          {choices.map((k) => (
            <button key={k} type="button" className={by === k ? 'on' : ''} aria-pressed={by === k} onClick={() => setBy(k)}>{NAME[k]}</button>
          ))}
        </div>
      </div>

      <Problem error={q.error && friendly(q.error)} />
      {d && (
        <>
          <div className="kpis">
            <div><span>Sales</span><strong>{d.total.sales.toLocaleString('en-SG')}</strong></div>
            <div><span>Median price</span><strong>{money(d.total.median_price)}</strong></div>
            <div><span>Median per m²</span><strong>{money(d.total.median_psm)}</strong></div>
            <div><span>Typical size</span><strong>{Number(d.total.avg_area).toFixed(0)} m²</strong></div>
          </div>

          {rows.length > 0 && (
            <figure className="explorer-chart">
              <figcaption>
                Median price by {NAME[shown].toLowerCase()}
                {canDrill && shown !== 'year' && <small> · select a bar to look inside</small>}
              </figcaption>
              {shown === 'year' ? (
                <ResponsiveContainer width="100%" height={260}>
                  <LineChart data={chartRows} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
                    <CartesianGrid stroke={CHART.grid} vertical={false} />
                    <XAxis dataKey="key" stroke={CHART.muted} fontSize={12} />
                    <YAxis stroke={CHART.muted} fontSize={12} tickFormatter={shortMoney} width={56} domain={['auto', 'auto']} />
                    <Tooltip content={<Tip dim={shown} />} />
                    <Line dataKey="median_price" stroke={CHART.ink} strokeWidth={2} dot={{ r: 4 }} activeDot={{ r: 6 }} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              ) : (
                <ResponsiveContainer width="100%" height={Math.max(160, chartRows.length * 30 + 30)}>
                  <BarChart data={chartRows} layout="vertical" margin={{ top: 0, right: 24, bottom: 0, left: 8 }}>
                    <CartesianGrid stroke={CHART.grid} horizontal={false} />
                    <XAxis type="number" stroke={CHART.muted} fontSize={12} tickFormatter={shortMoney} />
                    <YAxis type="category" dataKey="key" width={128} stroke={CHART.muted} fontSize={12}
                           tickFormatter={(v) => label(shown, v)} interval={0} />
                    <Tooltip content={<Tip dim={shown} />} cursor={{ fill: '#eef2fb' }} />
                    <Bar dataKey="median_price" barSize={16} radius={[0, 4, 4, 0]} isAnimationActive={false}
                         onClick={(e) => canDrill && drill(e.key)} cursor={canDrill ? 'pointer' : 'default'}>
                      {chartRows.map((r) => <Cell key={r.key} fill={CHART.ink} />)}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              )}
            </figure>
          )}

          {rows.length > 0 && (
            <table className="data">
              <thead><tr><th>{NAME[shown]}</th><th>Sales</th><th>Median price</th><th>Per m²</th><th>vs {crumbs.length ? label(crumbs.at(-1), filters[crumbs.at(-1)]) : 'Singapore'}</th></tr></thead>
              <tbody>
                {chartRows.map((r) => {
                  const diff = 100 * (r.median_price / d.total.median_price - 1);
                  return (
                    <tr key={r.key}>
                      <td>{canDrill ? <button type="button" className="link" onClick={() => drill(r.key)}>{label(shown, r.key)}</button> : label(shown, r.key)}</td>
                      <td>{r.sales.toLocaleString('en-SG')}</td>
                      <td>{money(r.median_price)}</td>
                      <td>{money(r.median_psm)}</td>
                      <td className={shown === 'year' || Math.abs(diff) < 0.5 ? '' : diff < 0 ? 'good' : 'bad'}>{diff > 0 ? '+' : ''}{diff.toFixed(1)}%</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

function Tip({ active, payload, dim }) {
  if (!active || !payload?.length) return null;
  const r = payload[0].payload;
  return (
    <div className="chart-tip">
      <strong>{label(dim, r.key)}</strong>
      <div>Median {money(r.median_price)}</div>
      <div>{r.sales.toLocaleString('en-SG')} sales · {money(r.median_psm)} per m²</div>
    </div>
  );
}
