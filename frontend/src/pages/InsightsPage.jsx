import { useState } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { CHART, flatLabel, title } from '../components/ui';
import MarketExplorer from '../components/MarketExplorer';
import { useApi } from '../hooks/useApi';

const band = (b) => (typeof b === 'number' ? `from $${b / 1000}k` : b);

export default function InsightsPage() {
  const [days, setDays] = useState(7);
  const s = useApi('/api/analytics/searches', { days });
  const towns = useApi('/api/towns');
  const [town, setTown] = useState('');
  const r = useApi('/api/analytics/reviews', { town });
  const d = s.data || {};

  return (
    <div className="stack">
      <MarketExplorer />
      <section className="panel">
        <div className="panel-head">
          <h2>What other buyers are looking for</h2>
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period">
            <option value={1}>Last 24 hours</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option>
          </select>
        </div>
        <div className="insight-grid">
          <Chart title="Most searched towns" data={(d.top_towns || []).map((t) => ({ name: title(t._id), value: t.searches }))} />
          <Chart title="Budgets" data={(d.budget_bands || []).map((b) => ({ name: band(b._id), value: b.searches }))} />
          <Chart title="Flat types" data={(d.flat_types || []).map((f) => ({ name: flatLabel(f._id), value: f.searches }))} />
          <Chart title="Searches per day" data={(d.per_day || []).map((p) => ({ name: String(p._id).slice(5, 10), value: p.searches }))} />
          <Chart title="How buyers searched" data={(d.by_source || []).map((x) => ({ name: x._id === 'nl' ? 'Typed (JevAI)' : 'Filters', value: x.searches }))} />
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>How residents rate where they live</h2>
          <select value={town} onChange={(e) => setTown(e.target.value)} aria-label="Town">
            <option value="">All towns</option>
            {(towns.data || []).map((t) => <option key={t.town_name} value={t.town_name}>{title(t.town_name)}</option>)}
          </select>
        </div>
        {r.data?.length === 0 && <p className="hint">No rated aspects yet{town ? ' in this town' : ''}.</p>}
        <dl className="aspect-scores">
          {(r.data || []).map((a) => (
            <div key={a.aspect}>
              <dt>{a.aspect}</dt>
              <dd><span className="bar"><span style={{ width: `${(a.avg_rating / 5) * 100}%` }} /></span>
                {a.avg_rating} of 5 <small>from {a.reviews}</small></dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}

function Chart({ title, data }) {
  return (
    <figure className="mini-chart">
      <figcaption>{title}</figcaption>
      {data.length === 0 ? <p className="hint">No data yet.</p> : (
        <ResponsiveContainer width="100%" height={180}>
          <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -20 }}>
            <CartesianGrid stroke={CHART.grid} vertical={false} />
            <XAxis dataKey="name" stroke={CHART.muted} interval={0} angle={-30} textAnchor="end" height={50} fontSize={12} />
            <YAxis allowDecimals={false} stroke={CHART.muted} fontSize={12} />
            <Tooltip />
            <Bar dataKey="value" name="Searches" fill={CHART.ink} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      )}
    </figure>
  );
}
