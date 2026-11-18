import { Component, useCallback, useEffect, useRef, useState } from 'react';
import { api, auth } from './api/client';
import { useAsk, useConversations, useDocuments, useUpload } from './hooks/useConversations';
import { MessageList } from './components/AnswerView';
import { Composer } from './components/Composer';
import { AuthDialog, ConfirmDialog, ConversationList, Sidebar } from './components/Dialogs';
import { UploadPanel } from './components/UploadPanel';
import './styles.css';

function mobileQuery() { return window.matchMedia('(max-width: 720px)').matches; }
function newKey() { return globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`; }

export class ErrorBoundary extends Component {
  constructor(props) { super(props); this.state = { error: false }; }
  static getDerivedStateFromError() { return { error: true }; }
  render() {
    if (this.state.error) return <main className="fatal-error" role="alert"><h1>CiteRAG hit a problem</h1><p>Reload the page to continue.</p><button onClick={() => window.location.reload()}>Reload</button></main>;
    return this.props.children;
  }
}

function App() {
  const [authVersion, setAuthVersion] = useState(0);
  const [authOpen, setAuthOpen] = useState(false);
  const [conversationId, setConversationId] = useState(null);
  const [conversationState, setConversationState] = useState('new');
  const [messages, setMessages] = useState([]);
  const [documentIds, setDocumentIds] = useState([]);
  const [draft, setDraft] = useState('');
  const [toast, setToast] = useState('');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [isMobile, setIsMobile] = useState(mobileQuery);
  const [theme, setTheme] = useState(() => localStorage.getItem('citerag-theme') || 'system');
  const [confirm, setConfirm] = useState(null);
  const [lastUploadName, setLastUploadName] = useState('');
  const menuButton = useRef(null);
  const newChatButton = useRef(null);
  const conversationFetch = useRef(null);
  const askController = useAsk();
  const chats = useConversations(authVersion);
  const docs = useDocuments(authVersion);
  const refreshDocuments = docs.refresh;
  const uploadedReady = useCallback((id) => {
    setDocumentIds([id]);
    refreshDocuments();
    setToast('Document ready to chat');
  }, [refreshDocuments]);
  const uploaded = useUpload(authVersion, uploadedReady);

  useEffect(() => {
    const onResize = () => setIsMobile(mobileQuery());
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('citerag-theme', theme);
  }, [theme]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(() => setToast(''), 3200);
    return () => clearTimeout(timer);
  }, [toast]);

  const cancelConversationRequest = useCallback(() => {
    conversationFetch.current?.abort();
    conversationFetch.current = null;
    askController.cancel();
  }, [askController]);

  const discardDraftAnd = (action) => {
    if (draft.trim() && !window.confirm('Discard your unsent draft?')) return;
    setDraft('');
    action();
  };

  const newChat = () => discardDraftAnd(() => {
    cancelConversationRequest();
    setConversationId(null); setMessages([]); setDocumentIds([]); setConversationState('new');
    uploaded.clear();
    setSidebarOpen(false);
  });

  const openConversation = async (id) => discardDraftAnd(async () => {
    cancelConversationRequest();
    setSidebarOpen(false);
    if (isMobile) requestAnimationFrame(() => menuButton.current?.focus());
    const controller = new AbortController();
    conversationFetch.current = controller;
    setConversationState('loading'); setConversationId(id); setMessages([]);
    try {
      const conversation = await api.request(`/api/v1/conversations/${id}`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setDocumentIds(Array.isArray(conversation.document_ids) ? conversation.document_ids : []);
      setMessages(Array.isArray(conversation.messages) ? conversation.messages : []);
      setConversationState('ready');
      setSidebarOpen(false);
      requestAnimationFrame(() => menuButton.current?.focus());
    } catch (error) {
      if (error.name !== 'AbortError') { setConversationState('failed'); setToast(error.message); }
    }
  });

  const runAsk = async (payload, retryIndex = -1) => {
    if (!auth.hasToken() || askController.loading) return;
    const userMessage = { id: `user-${payload.idempotencyKey}`, role: 'user', content: payload.question };
    const loadingMessage = { id: `assistant-${payload.idempotencyKey}`, role: 'assistant', loading: true, content: '' };
    setConversationState('loading');
    setMessages((current) => retryIndex >= 0
      ? current.map((message, index) => index === retryIndex ? loadingMessage : message)
      : [...current, userMessage, loadingMessage]);
    try {
      const result = await askController.ask({
        question: payload.question,
        conversationId: payload.conversationId,
        documentIds: payload.documentIds,
        idempotencyKey: payload.idempotencyKey,
      });
      if (!result) return;
      setConversationId(result.conversation_id);
      setConversationState('ready');
      setMessages((current) => [...current.filter((message) => message.id !== loadingMessage.id), {
        id: loadingMessage.id, role: 'assistant', content: result.answer,
        citations: result.citations, structured: { found: result.found, summary: result.summary, points: result.points },
      }]);
      chats.refresh();
    } catch (error) {
      const retry = { ...payload, conversationId: payload.conversationId };
      setConversationState('failed');
      setMessages((current) => current.map((message) => message.id === loadingMessage.id
        ? { ...message, loading: false, failed: true, error: error.message, retry } : message));
    }
  };

  const submitQuestion = (question) => {
    if (!auth.hasToken()) { setAuthOpen(true); return; }
    const payload = { question, conversationId, documentIds: [...documentIds], idempotencyKey: newKey() };
    runAsk(payload);
  };

  const retryQuestion = (payload) => runAsk(payload, messages.findIndex((message) => message.failed && message.retry === payload));

  const renameConversation = async (id, title) => {
    try { await chats.rename(id, title); setToast('Conversation renamed'); }
    catch (error) { setToast(error.message); }
  };

  const requestDeleteConversation = (item) => setConfirm({
    title: 'Delete this conversation?',
    description: 'Its messages and saved answer history will be permanently deleted.',
    confirmLabel: 'Delete conversation',
    action: async () => {
      await chats.remove(item.id);
      if (conversationId === item.id) { setConversationId(null); setMessages([]); setConversationState('new'); }
      setToast('Conversation deleted');
      requestAnimationFrame(() => newChatButton.current?.focus());
    },
  });

  const requestDeleteDocument = (item) => setConfirm({
    title: 'Delete this document?',
    description: `“${item.filename}” and its indexed content will be permanently deleted. Answers that cited it will be removed from history.`,
    confirmLabel: 'Delete document',
    action: async () => {
      await api.request(`/api/v1/documents/${item.document_id}`, { method: 'DELETE' });
      setDocumentIds((ids) => ids.filter((id) => id !== item.document_id));
      docs.refresh(); setToast('Document deleted');
      requestAnimationFrame(() => newChatButton.current?.focus());
    },
  });

  const confirmDelete = async () => {
    const action = confirm?.action;
    setConfirm(null);
    try { await action?.(); } catch (error) { setToast(error.message); }
  };

  const onAuthSuccess = () => {
    setAuthOpen(false); setAuthVersion((version) => version + 1); setToast('Signed in');
  };

  const signOut = async () => {
    try { await api.request('/api/v1/auth/logout', { method: 'POST' }); } catch { /* Expired sessions still clear locally. */ }
    auth.clear(); cancelConversationRequest();
    setAuthVersion(0); setConversationId(null); setMessages([]); setDocumentIds([]); setConversationState('new');
    uploaded.clear(); setToast('Signed out');
  };

  const handleSidebarToggle = () => {
    setSidebarOpen((open) => {
      if (open) requestAnimationFrame(() => menuButton.current?.focus());
      return !open;
    });
  };

  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key === 'Escape' && sidebarOpen && isMobile) {
        setSidebarOpen(false);
        requestAnimationFrame(() => menuButton.current?.focus());
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [sidebarOpen, isMobile]);

  return <div className="app-shell">
    <Sidebar open={sidebarOpen} mobile={isMobile} onClose={() => { setSidebarOpen(false); menuButton.current?.focus(); }}
      onNewChat={newChat} newChatButtonRef={newChatButton} theme={theme} onThemeChange={setTheme} documents={docs.documents} documentError={docs.error}
      onDeleteDocument={requestDeleteDocument} signedIn={Boolean(authVersion)}>
      <ConversationList conversations={chats.items} activeId={conversationId} loading={chats.loading}
        onOpen={openConversation} onRename={renameConversation} onDelete={requestDeleteConversation} />
    </Sidebar>

    <main className="main">
      <header className="topbar">
        <button ref={menuButton} className="icon-button menu-button" type="button" aria-label={sidebarOpen ? 'Close sidebar' : 'Open sidebar'}
          aria-expanded={sidebarOpen} aria-controls="workspace-sidebar" onClick={handleSidebarToggle}>☰</button>
        <div className="mobile-title">CiteRAG</div>
        <div className="topbar-spacer" />
        {authVersion ? <button className="auth-button" type="button" onClick={signOut}>Sign out</button>
          : <button className="auth-button" type="button" onClick={() => setAuthOpen(true)}>Sign in</button>}
        <a className="docs-link" href="/openapi.json" target="_blank" rel="noreferrer">API schema ↗</a>
      </header>

      <section className="chat" aria-label="Chat">
        {conversationState !== 'new' && <h1 className="sr-only">Conversation</h1>}
        {conversationState === 'new' && messages.length === 0 && <div className="welcome">
          <div className="welcome-icon" aria-hidden="true">✦</div>
          <h1>What can I help you understand?</h1>
          <p>Upload a document, then ask questions and get answers grounded in its content.</p>
          <div className="suggestions" aria-label="Suggested questions">
            {['Summarize this document', 'What are the key points?', 'Find the most important facts'].map((suggestion) => <button key={suggestion} type="button" onClick={() => setDraft(suggestion)}>{suggestion} <span aria-hidden="true">↗</span></button>)}
          </div>
        </div>}
        {conversationState === 'loading' && messages.length === 0 && <p className="conversation-status" role="status">Loading conversation…</p>}
        {conversationState === 'failed' && messages.length === 0 && <p className="conversation-status error-text" role="alert">Could not open this conversation.</p>}
        <MessageList messages={messages} onRetry={retryQuestion} />
      </section>

      <div className="composer-area">
        <UploadPanel progress={uploaded.progress} status={uploaded.status} error={uploaded.error} filename={lastUploadName} onClear={uploaded.clear} />
        <Composer disabled={askController.loading || !authVersion || ['uploading', 'pending', 'processing'].includes(uploaded.status)}
          onSubmit={submitQuestion} onUpload={(file) => { setLastUploadName(file.name); uploaded.upload(file).then(() => docs.refresh()); }}
          value={draft} onChange={setDraft} />
      </div>
      <div className="sr-only" aria-live="polite" role="status">{askController.loading ? 'Waiting for an answer.' : toast}</div>
    </main>

    <AuthDialog open={authOpen} onClose={() => setAuthOpen(false)} onSuccess={onAuthSuccess} onError={(error) => setToast(error.message)} />
    {confirm && <ConfirmDialog {...confirm} onCancel={() => setConfirm(null)} onConfirm={confirmDelete} />}
      {toast && <div className="toast" role="status" aria-live="polite">{toast}</div>}
  </div>;
}

export default function Root() { return <ErrorBoundary><App /></ErrorBoundary>; }
