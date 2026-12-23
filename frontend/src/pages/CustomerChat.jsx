import { useEffect, useState } from 'react';
import { Send, Loader2, ShieldCheck } from 'lucide-react';
import { fetchShipments, sendCustomerMessage, startChat } from '../services/api';
import { StatusBadge } from '../components/StatusBadge';

export default function CustomerChat({ initialAwb }) {
  const [shipments, setShipments] = useState([]);
  const [awb, setAwb] = useState(initialAwb || '');
  const [language, setLanguage] = useState('');
  const [convId, setConvId] = useState('');
  const [state, setState] = useState('');
  const [outcome, setOutcome] = useState('');
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    fetchShipments({ limit: 50 }).then((res) => {
      const rows = res.data || [];
      setShipments(rows);
      if (!awb && rows.length) setAwb(rows[0].awb);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    if (initialAwb) setAwb(initialAwb);
  }, [initialAwb]);

  const handleStart = async () => {
    if (!awb.trim()) return;
    setLoading(true);
    setError('');
    try {
      const res = await startChat(awb.trim(), language);
      setConvId(res.conversation_id);
      setState(res.state);
      setOutcome('');
      setMessages((res.messages || []).map((m) => ({
        sender: 'agent',
        text: m.text,
        ts: new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' }),
      })));
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not start conversation.');
    } finally {
      setLoading(false);
    }
  };

  const handleSend = async (e) => {
    e.preventDefault();
    if (!convId || !input.trim() || loading) return;
    const text = input.trim();
    const ts = new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
    setMessages((prev) => [...prev, { sender: 'customer', text, ts }]);
    setInput('');
    setLoading(true);
    setError('');
    try {
      const res = await sendCustomerMessage(convId, text);
      setState(res.state || state);
      setOutcome(res.outcome || outcome);
      const replyTs = new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
      if (res.messages?.length) {
        setMessages((prev) => [...prev, ...res.messages.map((m) => ({ sender: 'agent', text: m.text, ts: replyTs }))]);
      }
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to send message.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="max-w-2xl mx-auto space-y-4">
      <div className="bg-amber-50 border border-amber-200 rounded-xl px-4 py-2.5 text-xs text-amber-900">
        Simulated WhatsApp-style customer chat for pilot testing. No live WhatsApp Business messages are sent.
      </div>

      <div className="bg-white rounded-xl border border-slate-200 p-4 flex flex-wrap gap-2 items-end">
        <div className="flex-1 min-w-44">
          <label className="block text-xs font-medium text-slate-600 mb-1">Shipment AWB</label>
          <input
            list="awb-options"
            value={awb}
            onChange={(e) => setAwb(e.target.value)}
            placeholder="Enter or pick AWB..."
            className="w-full px-3 py-2 text-sm border border-slate-300 rounded-lg font-mono"
          />
          <datalist id="awb-options">
            {shipments.map((s) => (
              <option key={s.awb} value={s.awb}>{s.brand} · {s.reason_code}</option>
            ))}
          </datalist>
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Start Language</label>
          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            className="px-3 py-2 text-sm border border-slate-300 rounded-lg bg-white"
          >
            <option value="">Auto</option>
            <option value="en">English</option>
            <option value="hinglish">Hinglish</option>
            <option value="hi">Hindi</option>
            <option value="ta">Tamil</option>
          </select>
        </div>
        <button
          onClick={handleStart}
          disabled={loading || !awb.trim()}
          className="px-4 py-2 rounded-lg bg-emerald-600 text-white text-sm font-medium hover:bg-emerald-700 disabled:opacity-50 cursor-pointer"
        >
          Start Chat
        </button>
      </div>

      {error && <div className="text-xs px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-800">{error}</div>}

      <div className="rounded-2xl overflow-hidden border border-slate-200 shadow-sm bg-[#efeae2]">
        <div className="bg-[#075e54] text-white px-4 py-3 flex items-center justify-between">
          <div>
            <div className="font-semibold text-sm flex items-center gap-1.5">
              <ShieldCheck className="w-4 h-4 text-emerald-300" /> Dellivery Support
            </div>
            <div className="text-[11px] text-emerald-100 font-mono">{awb || 'Select a shipment'}</div>
          </div>
          <div className="flex items-center gap-2">
            {state && <StatusBadge state={state} />}
          </div>
        </div>

        <div className="p-4 space-y-2.5 min-h-[380px] max-h-[460px] overflow-y-auto">
          {messages.length === 0 && (
            <div className="text-center text-xs text-slate-600 pt-24">Click &ldquo;Start Chat&rdquo; to simulate an NDR rescue conversation.</div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`flex ${m.sender === 'customer' ? 'justify-end' : 'justify-start'}`}>
              <div
                className={`max-w-[82%] rounded-xl px-3.5 py-2 text-sm shadow-xs ${
                  m.sender === 'customer' ? 'bg-[#d9fdd3] text-slate-900' : 'bg-white text-slate-900'
                }`}
              >
                <div className="whitespace-pre-wrap">{m.text}</div>
                <div className="text-[10px] text-slate-500 mt-1 text-right">{m.ts}</div>
              </div>
            </div>
          ))}
          {loading && (
            <div className="flex justify-start">
              <div className="bg-white rounded-xl px-3 py-2 text-xs text-slate-500 inline-flex items-center gap-1.5">
                <Loader2 className="w-3.5 h-3.5 animate-spin" /> Typing...
              </div>
            </div>
          )}
        </div>

        {outcome && (
          <div className="px-4 py-1.5 bg-emerald-50 border-t border-emerald-200 text-xs text-emerald-900 text-center">
            Outcome: <strong className="uppercase">{outcome}</strong> · Status: {state}
          </div>
        )}

        <form onSubmit={handleSend} className="p-3 bg-[#f0f2f5] flex gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={!convId || loading || state === 'OPTED_OUT'}
            placeholder={
              state === 'OPTED_OUT'
                ? 'You have opted out of messages for this order.'
                : 'Type in English, Hinglish, Hindi, or Tamil (or STOP)...'
            }
            className="flex-1 px-3.5 py-2 rounded-full bg-white text-sm border border-slate-200 focus:outline-none disabled:bg-slate-100"
          />
          <button
            type="submit"
            disabled={!convId || !input.trim() || loading || state === 'OPTED_OUT'}
            className="w-10 h-10 rounded-full bg-[#075e54] text-white flex items-center justify-center disabled:opacity-50 cursor-pointer"
          >
            <Send className="w-4 h-4" />
          </button>
        </form>
      </div>
    </div>
  );
}
