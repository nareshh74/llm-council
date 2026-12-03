import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import './Sidebar.css';

export default function Sidebar({
  conversations,
  currentConversationId,
  onSelectConversation,
  onNewConversation,
  onRestarted,
  isCouncilBusy,
}) {
  const [query, setQuery] = useState('');
  const [restartLabel, setRestartLabel] = useState('Restart Council');
  const [restartError, setRestartError] = useState('');
  const restartController = useRef(null);
  const resetTimer = useRef(null);
  const restartPending = restartLabel === 'Restarting...';
  const restartComplete = restartLabel === 'Restarted';

  useEffect(() => () => {
    restartController.current?.abort();
    restartController.current = null;
    clearTimeout(resetTimer.current);
  }, []);

  const handleRestart = async () => {
    if (restartController.current) return;
    const controller = new AbortController();
    restartController.current = controller;
    const { signal } = controller;
    setRestartError('');
    setRestartLabel('Restarting...');

    try {
      const { pid } = await api.restartCouncil({ signal });
      await api.waitForRestart(pid, { signal });
      if (signal.aborted) return;
      setRestartLabel('Restarted');
      onRestarted();
      resetTimer.current = setTimeout(() => {
        restartController.current = null;
        setRestartLabel('Restart Council');
      }, 2500);
    } catch (error) {
      if (signal.aborted) return;
      restartController.current = null;
      setRestartLabel('Restart Council');
      setRestartError(error.message);
    }
  };

  const q = query.trim().toLowerCase();
  const shown = q
    ? conversations.filter((c) => (c.title || 'New Conversation').toLowerCase().includes(q))
    : conversations;

  return (
    <div className="sidebar">
      <div className="sidebar-header">
        <h1>LLM Council</h1>
        <button className="new-conversation-btn" onClick={onNewConversation}>
          + New Conversation
        </button>
        <input
          className="conversation-search"
          type="search"
          placeholder="Search conversations"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      <div className="conversation-list">
        {shown.length === 0 ? (
          <div className="no-conversations">
            {conversations.length === 0 ? 'No conversations yet' : 'No matching conversations'}
          </div>
        ) : (
          shown.map((conv) => (
            <div
              key={conv.id}
              className={`conversation-item ${
                conv.id === currentConversationId ? 'active' : ''
              }`}
              onClick={() => onSelectConversation(conv.id)}
            >
              <div className="conversation-title">
                {conv.title || 'New Conversation'}
              </div>
              <div className="conversation-meta">
                {conv.message_count} messages
              </div>
              {conv.folder && (
                <div className="conversation-folder" title={conv.folder}>
                  {conv.folder.split(/[\\/]/).filter(Boolean).pop()}
                </div>
              )}
            </div>
          ))
        )}
      </div>
      <div className="sidebar-footer">
        <button
          className="restart-council-btn"
          type="button"
          disabled={isCouncilBusy || restartPending || restartComplete}
          onClick={handleRestart}
        >
          {restartLabel}
        </button>
        <span className="restart-council-status" role="status">
          {restartPending ? 'Restarting Council...' : restartComplete ? 'Council restarted.' : ''}
        </span>
        {restartError && <p className="restart-council-error" role="alert">{restartError}</p>}
      </div>
    </div>
  );
}
