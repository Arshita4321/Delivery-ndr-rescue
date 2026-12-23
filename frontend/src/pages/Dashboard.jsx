import { useEffect, useState } from 'react';
import { RefreshCw, MessageSquare, UserCheck, AlertTriangle, CheckCircle2, IndianRupee, Clock } from 'lucide-react';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, PieChart, Pie, Cell, Legend } from 'recharts';
import { fetchMetrics, fetchShipments, triggerSync } from '../services/api';
import { StatusBadge, formatReason, formatTime } from '../components/StatusBadge';

const PIE_COLORS = ['#0ea5e9', '#10b981', '#f59e0b', '#8b5cf6', '#f43f5e'];

function MetricCard({ label, value, sub, icon: Icon, accent = 'text-slate-700' }) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</span>
        {Icon && <Icon className={`w-4 h-4 ${accent}`} />}
      </div>
      <div className="mt-2 text-2xl font-semibold text-slate-900">{value}</div>
      {sub && <div className="mt-1 text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

export default function Dashboard({ onOpenConversation, onOpenChat }) {
  const [metrics, setMetrics] = useState(null);
  const [shipments, setShipments] = useState([]);
  const [filters, setFilters] = useState({ reason_code: '', state: '', language: '', brand: '', date: '', search: '' });
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    const id = setTimeout(() => setDebouncedSearch(filters.search), 250);
    return () => clearTimeout(id);
  }, [filters.search]);

  const load = async (activeFilters = { ...filters, search: debouncedSearch }) => {
    try {
      const clean = Object.fromEntries(Object.entries(activeFilters).filter(([, v]) => v));
      const [m, s] = await Promise.all([fetchMetrics(), fetchShipments(clean)]);
      setMetrics(m);
      setShipments(s.data || []);
    } catch (err) {
      setNotice({ type: 'error', text: err.response?.data?.detail || 'Could not reach backend API.' });
    }
  };

  useEffect(() => {
    const effective = { ...filters, search: debouncedSearch };
    load(effective);
    const id = setInterval(() => load(effective), 10000);
    return () => clearInterval(id);
  }, [filters.reason_code, filters.state, filters.language, filters.brand, filters.date, debouncedSearch]);

  const handleSync = async () => {
    setSyncing(true);
    setNotice(null);
    try {
      const res = await triggerSync({ max_pages: 1, per_page: 20 });
      setNotice({ type: 'info', text: `Synced ${res.ingested} new NDR event(s) from TMS.` });
      await load({ ...filters, search: debouncedSearch });
    } catch (err) {
      setNotice({ type: 'error', text: err.response?.data?.detail || 'TMS sync failed (check TMS_API_KEY in .env).' });
    } finally {
      setSyncing(false);
    }
  };

  const reasonData = Object.entries(metrics?.by_reason || {}).map(([name, value]) => ({
    name: name.replace('CUSTOMER_', '').replace('_REQUESTED', ''),
    value,
  }));
  const langData = Object.entries(metrics?.by_language || {}).map(([name, value]) => ({ name, value }));
  const brands = Object.keys(metrics?.by_brand || {}).sort();

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">NDR Operations Dashboard</h1>
          <p className="text-sm text-slate-500">Live metrics from stored events and confirmed TMS outcomes.</p>
        </div>
        <button
          onClick={handleSync}
          disabled={syncing}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg bg-slate-900 text-white text-sm font-medium hover:bg-slate-800 disabled:opacity-60 cursor-pointer"
        >
          <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
          Sync TMS NDRs
        </button>
      </div>

      {notice && (
        <div
          className={`text-sm px-3.5 py-2 rounded-lg border ${
            notice.type === 'error'
              ? 'bg-rose-50 border-rose-200 text-rose-900'
              : 'bg-sky-50 border-sky-200 text-sky-900'
          }`}
        >
          {notice.text}
        </div>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <MetricCard label="Total NDRs" value={metrics?.total_ndr ?? 0} sub={`${metrics?.contacted ?? 0} contacted`} icon={AlertTriangle} accent="text-amber-600" />
        <MetricCard label="Rescued" value={metrics?.rescued ?? 0} sub={`${metrics?.rescued_pct ?? 0}% of contacted`} icon={CheckCircle2} accent="text-emerald-600" />
        <MetricCard label="RTO / Handoff" value={`${metrics?.rto_count ?? 0} / ${metrics?.human_handoff_count ?? 0}`} sub={`${metrics?.resolved ?? 0} total resolved`} icon={UserCheck} accent="text-rose-600" />
        <MetricCard label="Median Resolve" value={`${metrics?.median_time_to_resolve_minutes ?? 0} min`} sub={`₹${metrics?.cost_per_rescued_inr ?? 0} / rescued`} icon={Clock} accent="text-sky-600" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 p-4">
          <div className="text-sm font-medium text-slate-800 mb-3">NDR Volume by Failure Reason</div>
          <div className="h-52">
            {reasonData.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={reasonData}>
                  <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Bar dataKey="value" fill="#0f172a" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-sm text-slate-400">No NDR events yet</div>
            )}
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <div className="flex items-center justify-between mb-3">
            <span className="text-sm font-medium text-slate-800">Languages</span>
            <span className="inline-flex items-center gap-1 text-xs text-slate-500">
              <IndianRupee className="w-3 h-3" />
              {metrics?.total_llm_cost_inr ?? 0} total AI cost
            </span>
          </div>
          <div className="h-52">
            {langData.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={langData}
                    dataKey="value"
                    nameKey="name"
                    cx="50%"
                    cy="50%"
                    outerRadius={66}
                    label={({ name, value }) => `${name}: ${value}`}
                  >
                    {langData.map((_, i) => (
                      <Cell key={i} fill={PIE_COLORS[i % PIE_COLORS.length]} />
                    ))}
                  </Pie>
                  <Legend />
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-sm text-slate-400">No conversations yet</div>
            )}
          </div>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        <div className="p-4 border-b border-slate-200 flex flex-wrap gap-2 items-center">
          <input
            id="filter-search"
            name="search"
            aria-label="Search AWB or customer"
            type="text"
            placeholder="Search AWB or customer..."
            value={filters.search}
            onChange={(e) => setFilters({ ...filters, search: e.target.value })}
            className="w-56 px-3 py-1.5 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-400"
          />
          <select
            id="filter-reason"
            name="reason_code"
            aria-label="Filter by failure reason"
            value={filters.reason_code}
            onChange={(e) => setFilters({ ...filters, reason_code: e.target.value })}
            className="px-2.5 py-1.5 text-sm border border-slate-300 rounded-lg bg-white"
          >
            <option value="">All reasons</option>
            <option value="CUSTOMER_NOT_REACHABLE">Not reachable</option>
            <option value="ADDRESS_ISSUE">Address issue</option>
            <option value="FUTURE_DELIVERY_REQUESTED">Future delivery</option>
            <option value="CUSTOMER_REFUSED">Refused</option>
            <option value="COD_NOT_READY">COD not ready</option>
          </select>
          <select
            id="filter-state"
            name="state"
            aria-label="Filter by shipment state"
            value={filters.state}
            onChange={(e) => setFilters({ ...filters, state: e.target.value })}
            className="px-2.5 py-1.5 text-sm border border-slate-300 rounded-lg bg-white"
          >
            <option value="">All states</option>
            <option value="NEW">New</option>
            <option value="AWAITING_CUSTOMER">Awaiting customer</option>
            <option value="WRITE_PENDING">Write pending</option>
            <option value="RESCUED">Rescued</option>
            <option value="RTO_CONFIRMED">RTO confirmed</option>
            <option value="HUMAN_HANDOFF">Human handoff</option>
            <option value="OPTED_OUT">Opted out</option>
            <option value="CLOSED">Closed</option>
          </select>
          <select
            id="filter-language"
            name="language"
            aria-label="Filter by language"
            value={filters.language}
            onChange={(e) => setFilters({ ...filters, language: e.target.value })}
            className="px-2.5 py-1.5 text-sm border border-slate-300 rounded-lg bg-white"
          >
            <option value="">All languages</option>
            <option value="en">English</option>
            <option value="hinglish">Hinglish</option>
            <option value="hi">Hindi</option>
            <option value="ta">Tamil</option>
          </select>
          <select
            id="filter-brand"
            name="brand"
            aria-label="Filter by brand"
            value={filters.brand}
            onChange={(e) => setFilters({ ...filters, brand: e.target.value })}
            className="px-2.5 py-1.5 text-sm border border-slate-300 rounded-lg bg-white"
          >
            <option value="">All brands</option>
            {brands.map((b) => (
              <option key={b} value={b}>{b}</option>
            ))}
          </select>
          <input
            id="filter-date"
            name="date"
            aria-label="Filter by date"
            type="date"
            value={filters.date}
            onChange={(e) => setFilters({ ...filters, date: e.target.value })}
            className="px-2.5 py-1.5 text-sm border border-slate-300 rounded-lg bg-white"
          />
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium text-slate-500 uppercase tracking-wide">
              <tr>
                <th className="px-4 py-3">AWB</th>
                <th className="px-4 py-3">Customer / Brand</th>
                <th className="px-4 py-3">Failure Reason</th>
                <th className="px-4 py-3">State</th>
                <th className="px-4 py-3">Lang</th>
                <th className="px-4 py-3">Last Activity</th>
                <th className="px-4 py-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {shipments.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-slate-400">
                    No shipments yet. Click &ldquo;Sync TMS NDRs&rdquo; to ingest failed deliveries.
                  </td>
                </tr>
              ) : (
                shipments.map((s) => (
                  <tr key={s.awb} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-mono text-xs text-slate-800">{s.awb}</td>
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{s.customer_name || '—'}</div>
                      <div className="text-xs text-slate-500">{s.brand} · {s.customer_phone_masked}</div>
                    </td>
                    <td className="px-4 py-3 text-slate-700">{formatReason(s.reason_code)}</td>
                    <td className="px-4 py-3"><StatusBadge state={s.state} /></td>
                    <td className="px-4 py-3 uppercase text-xs text-slate-600">{s.language}</td>
                    <td className="px-4 py-3 text-xs text-slate-500">{formatTime(s.last_activity)}</td>
                    <td className="px-4 py-3 text-right space-x-2">
                      {s.conversation_id ? (
                        <button
                          onClick={() => onOpenConversation(s.conversation_id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-slate-300 text-xs font-medium hover:bg-slate-100 cursor-pointer"
                        >
                          <MessageSquare className="w-3.5 h-3.5" /> View
                        </button>
                      ) : (
                        <button
                          onClick={() => onOpenChat(s.awb)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-emerald-600 text-white text-xs font-medium hover:bg-emerald-700 cursor-pointer"
                        >
                          Start Chat
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
