const STATE_STYLES = {
  RESCUED: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  RTO_CONFIRMED: 'bg-rose-100 text-rose-800 border-rose-200',
  OPTED_OUT: 'bg-slate-200 text-slate-700 border-slate-300',
  HUMAN_HANDOFF: 'bg-amber-100 text-amber-800 border-amber-200',
  WRITE_PENDING: 'bg-indigo-100 text-indigo-800 border-indigo-200',
  AWAITING_CUSTOMER: 'bg-sky-100 text-sky-800 border-sky-200',
  CLOSED: 'bg-slate-100 text-slate-700 border-slate-200',
  NEW: 'bg-slate-100 text-slate-600 border-slate-200',
  FAILED: 'bg-red-100 text-red-800 border-red-200',
};

export function StatusBadge({ state }) {
  const cls = STATE_STYLES[state] || 'bg-slate-100 text-slate-700 border-slate-200';
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium border ${cls}`}>
      {(state || 'UNKNOWN').replaceAll('_', ' ')}
    </span>
  );
}

export function formatTime(iso) {
  if (!iso) return '—';
  // SQLite drops the trailing Z on UTC timestamps; treat offset-less strings as UTC.
  const normalized = /(?:Z|[+-]\d{2}:\d{2})$/.test(iso) ? iso : `${iso}Z`;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime())
    ? '—'
    : d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
}

export function formatReason(code) {
  return (code || '').replaceAll('_', ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
}
