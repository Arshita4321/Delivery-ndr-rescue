import { useState } from 'react';
import { LayoutDashboard, MessageSquareText, Smartphone, PackageCheck } from 'lucide-react';
import Dashboard from './pages/Dashboard';
import Conversations from './pages/Conversations';
import CustomerChat from './pages/CustomerChat';

export default function App() {
  const [tab, setTab] = useState('dashboard');
  const [selectedConvId, setSelectedConvId] = useState('');
  const [chatAwb, setChatAwb] = useState('');

  const openConversation = (id) => {
    setSelectedConvId(id);
    setTab('conversations');
  };

  const openChat = (awb) => {
    setChatAwb(awb);
    setTab('chat');
  };

  const navItems = [
    { id: 'dashboard', label: 'Ops Dashboard', icon: LayoutDashboard },
    { id: 'conversations', label: 'Conversations', icon: MessageSquareText },
    { id: 'chat', label: 'Customer Chat', icon: Smartphone },
  ];

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="bg-white border-b border-slate-200 sticky top-0 z-10">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-lg bg-slate-900 text-white flex items-center justify-center">
              <PackageCheck className="w-4 h-4" />
            </div>
            <span className="font-semibold text-slate-900">Dellivery NDR Rescue</span>
          </div>
          <nav className="flex items-center gap-1">
            {navItems.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium cursor-pointer ${
                  tab === id ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                <Icon className="w-4 h-4" />
                <span className="hidden sm:inline">{label}</span>
              </button>
            ))}
          </nav>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 sm:px-6 py-6">
        {tab === 'dashboard' && (
          <Dashboard onOpenConversation={openConversation} onOpenChat={openChat} />
        )}
        {tab === 'conversations' && <Conversations initialId={selectedConvId} />}
        {tab === 'chat' && <CustomerChat initialAwb={chatAwb} />}
      </main>
    </div>
  );
}
