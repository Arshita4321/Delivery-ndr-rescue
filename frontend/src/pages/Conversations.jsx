import { useEffect, useState } from 'react';
import { UserCheck, Bot, Send, Clock } from 'lucide-react';
import { fetchConversation, fetchConversations, resumeAI, sendOperatorReply, takeoverConversation } from '../services/api';
import { StatusBadge, formatReason, formatTime } from '../components/StatusBadge';

export default function Conversations({ initialId }) {
  const [list, setList] = useState([]);
  const [selectedId, setSelectedId] = useState(initialId || '');
  const [detail, setDetail] = useState(null);
  const [operator, setOperator] = useState('Fatima (Ops)');
  const [replyText, setReplyText] = useState('');
  const [statusMsg, setStatusMsg] = useState('');

  const loadList = async () => {
    const res = await fetchConversations();
    const rows = res.data || [];
    setList(rows);
    if (!selectedId && rows.length) setSelectedId(rows[0].id);
  };

  const loadDetail = async (id) => {
    if (!id) return;
    const d = await fetchConversation(id);
    setDetail(d);
  };

  useEffect(() => {
    if (initialId) setSelectedId(initialId);
  }, [initialId]);

  useEffect(() => {
    loadList();
    const t = setInterval(loadList, 8000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    loadDetail(selectedId);
  }, [selectedId]);

  const handleTakeover = async () => {
    await takeoverConversation(detail.id, operator);
    setStatusMsg(`Assigned to ${operator}. AI paused.`);
    await loadDetail(detail.id);
    await loadList();
  };

  const handleResume = async () => {
    await resumeAI(detail.id);
    setStatusMsg('Returned control to AI agent.');
    await loadDetail(detail.id);
    await loadList();
  };

  const handleReply = async (e) => {
    e.preventDefault();
    if (!replyText.trim()) return;
    await sendOperatorReply(detail.id, operator, replyText);
    setReplyText('');
    setStatusMsg('Operator message sent.');
    await loadDetail(detail.id);
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 min-h-[72vh]">
      <div className="lg:col-span-4 bg-white rounded-xl border border-slate-200 overflow-hidden flex flex-col">
        <div className="px-4 py-3 border-b border-slate-200 font-medium text-sm text-slate-800">
          Conversations ({list.length})
        </div>
        <div className="divide-y divide-slate-100 overflow-y-auto max-h-[68vh]">
          {list.length === 0 && (
            <div className="p-6 text-center text-sm text-slate-400">No conversations yet.</div>
          )}
          {list.map((c) => (
            <button
              key={c.id}
              onClick={() => setSelectedId(c.id)}
              className={`w-full text-left px-4 py-3 hover:bg-slate-50 cursor-pointer ${selectedId === c.id ? 'bg-slate-100' : ''}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-xs text-slate-800">{c.awb}</span>
                <StatusBadge state={c.state} />
              </div>
              <div className="mt-1 text-xs text-slate-500 flex justify-between">
                <span>{formatReason(c.reason_code)}</span>
                <span className="uppercase">{c.language}</span>
              </div>
            </button>
          ))}
        </div>
      </div>

      <div className="lg:col-span-8 bg-white rounded-xl border border-slate-200 flex flex-col overflow-hidden">
        {!detail ? (
          <div className="p-10 text-center text-sm text-slate-400">Select a conversation to inspect transcript and timeline.</div>
        ) : (
          <>
            <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-sm font-semibold text-slate-900">{detail.awb}</span>
                  <StatusBadge state={detail.state} />
                  {detail.outcome && (
                    <span className="text-xs px-2 py-0.5 rounded bg-slate-100 text-slate-700">
                      outcome: {detail.outcome}
                    </span>
                  )}
                </div>
                <div className="text-xs text-slate-500 mt-0.5">
                  {detail.brand} · ₹{detail.cod_amount} · {detail.shipment?.city} ({detail.shipment?.pincode}) · {detail.customer_phone_masked}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  value={operator}
                  onChange={(e) => setOperator(e.target.value)}
                  className="w-32 px-2 py-1 text-xs border border-slate-300 rounded-md"
                  placeholder="Operator"
                />
                {detail.human_takeover ? (
                  <button
                    onClick={handleResume}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-emerald-600 text-white text-xs font-medium hover:bg-emerald-700 cursor-pointer"
                  >
                    <Bot className="w-3.5 h-3.5" /> Return to AI
                  </button>
                ) : (
                  <button
                    onClick={handleTakeover}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-amber-600 text-white text-xs font-medium hover:bg-amber-700 cursor-pointer"
                  >
                    <UserCheck className="w-3.5 h-3.5" /> Take Over
                  </button>
                )}
              </div>
            </div>

            {statusMsg && (
              <div className="px-4 py-1.5 text-xs bg-amber-50 border-b border-amber-200 text-amber-900">{statusMsg}</div>
            )}

            <div className="grid grid-cols-1 xl:grid-cols-5 flex-1">
              <div className="xl:col-span-3 p-4 space-y-2.5 bg-slate-50 overflow-y-auto max-h-[50vh]">
                {detail.messages.map((m) => (
                  <div
                    key={m.id}
                    className={`flex ${m.sender === 'customer' ? 'justify-start' : 'justify-end'}`}
                  >
                    <div
                      className={`max-w-[85%] rounded-xl px-3 py-2 text-sm shadow-xs ${
                        m.sender === 'customer'
                          ? 'bg-white border border-slate-200 text-slate-900'
                          : m.sender === 'operator'
                          ? 'bg-amber-600 text-white'
                          : 'bg-slate-900 text-white'
                      }`}
                    >
                      <div className="text-[10px] opacity-70 uppercase mb-0.5">{m.sender}</div>
                      <div>{m.text}</div>
                      <div className="text-[10px] opacity-60 mt-1 text-right">{formatTime(m.created_at)}</div>
                    </div>
                  </div>
                ))}
              </div>

              <div className="xl:col-span-2 p-4 border-l border-slate-200 overflow-y-auto max-h-[50vh]">
                <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500 mb-3">
                  <Clock className="w-3.5 h-3.5" /> Shipment Timeline
                </div>
                <ol className="space-y-3 border-l-2 border-slate-200 pl-3">
                  {detail.timeline.map((e) => (
                    <li key={e.id} className="text-xs">
                      <div className="font-medium text-slate-800">{e.event_type.replaceAll('_', ' ')}</div>
                      {e.detail && <div className="text-slate-600 mt-0.5">{e.detail}</div>}
                      <div className="text-slate-400 mt-0.5">{formatTime(e.at)}</div>
                    </li>
                  ))}
                </ol>
              </div>
            </div>

            <form onSubmit={handleReply} className="p-3 border-t border-slate-200 flex gap-2 bg-white">
              <input
                value={replyText}
                onChange={(e) => setReplyText(e.target.value)}
                disabled={detail.shipment?.opted_out}
                placeholder={detail.shipment?.opted_out ? 'Customer opted out (messages blocked)' : 'Send operator reply...'}
                className="flex-1 px-3 py-2 text-sm border border-slate-300 rounded-lg disabled:bg-slate-100"
              />
              <button
                type="submit"
                disabled={detail.shipment?.opted_out || !replyText.trim()}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-slate-900 text-white text-sm font-medium disabled:opacity-50 cursor-pointer"
              >
                <Send className="w-4 h-4" /> Send
              </button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}
