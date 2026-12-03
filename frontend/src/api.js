/**
 * API client for the LLM Council backend.
 */

export const API_BASE = import.meta.env.VITE_COUNCIL_API_URL || 'http://localhost:8001';

export const api = {
  async restartCouncil({ signal } = {}) {
    const timeout = AbortSignal.timeout(5000);
    const response = await fetch(`${API_BASE}/api/restart`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    }).catch(() => {
      throw new Error('Could not reach Council to request a restart.');
    });
    if (response.status !== 202) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || 'Could not restart Council.');
    }
    return response.json();
  },

  async waitForRestart(previousPid, { signal } = {}) {
    const deadline = performance.now() + 15000;
    while (performance.now() < deadline) {
      signal?.throwIfAborted();
      const remaining = Math.ceil(deadline - performance.now());
      const timeout = AbortSignal.timeout(Math.max(1, Math.min(remaining, 1000)));
      const response = await fetch(`${API_BASE}/`, {
        cache: 'no-store',
        signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      }).catch(() => null);
      if (response?.ok) {
        const health = await response.json().catch(() => null);
        if (health?.status === 'ok' && Number.isInteger(health.pid) && health.pid !== previousPid) {
          return;
        }
      }
      signal?.throwIfAborted();
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    throw new Error('Council did not come back within 15 seconds. If it stays offline, start it manually.');
  },

  /**
   * List all conversations.
   */
  async listConversations() {
    const response = await fetch(`${API_BASE}/api/conversations`);
    if (!response.ok) {
      throw new Error('Failed to list conversations');
    }
    return response.json();
  },

  /**
   * Create a new conversation.
   */
  async createConversation() {
    const response = await fetch(`${API_BASE}/api/conversations`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({}),
    });
    if (!response.ok) {
      throw new Error('Failed to create conversation');
    }
    return response.json();
  },

  /**
   * List subfolders for the folder picker (empty path lists the allowed roots).
   */
  async browse(path = '') {
    const response = await fetch(`${API_BASE}/api/browse?path=${encodeURIComponent(path)}`);
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || 'Failed to browse folders');
    }
    return response.json();
  },

  /**
   * Set the folder of a conversation that has no messages yet (null clears it).
   */
  async setFolder(conversationId, folder) {
    const response = await fetch(`${API_BASE}/api/conversations/${conversationId}/folder`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder }),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || 'Failed to set folder');
    }
    return response.json();
  },

  /**
   * Get a specific conversation.
   */
  async getConversation(conversationId) {
    const response = await fetch(
      `${API_BASE}/api/conversations/${conversationId}`
    );
    if (!response.ok) {
      throw new Error('Failed to get conversation');
    }
    return response.json();
  },

  /**
   * Send a message in a conversation.
   */
  async sendMessage(conversationId, content) {
    const response = await fetch(
      `${API_BASE}/api/conversations/${conversationId}/message`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ content }),
      }
    );
    if (!response.ok) {
      throw new Error('Failed to send message');
    }
    return response.json();
  },

  /**
   * Send a message and receive streaming updates.
   * @param {string} conversationId - The conversation ID
   * @param {string} content - The message content
   * @param {function} onEvent - Callback function for each event: (eventType, data) => void
   * @returns {Promise<void>}
   */
  async sendMessageStream(conversationId, content, onEvent) {
    const response = await fetch(
      `${API_BASE}/api/conversations/${conversationId}/message/stream`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ content }),
      }
    );

    if (!response.ok) {
      throw new Error('Failed to send message');
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      // An event ends at a blank line and can arrive split across chunks.
      buffer += decoder.decode(value, { stream: true });
      let end;
      while ((end = buffer.indexOf('\n\n')) !== -1) {
        const block = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        for (const line of block.split('\n')) {
          if (line.startsWith('data: ')) {
            try {
              const event = JSON.parse(line.slice(6));
              onEvent(event.type, event);
            } catch (e) {
              console.error('Failed to parse SSE event:', e);
            }
          }
        }
      }
    }
  },
};
