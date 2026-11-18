import { useEffect, useRef, useState } from 'react';
import { api, auth } from '../api/client';
import { DocumentList } from './DocumentList';
import { ThemeToggle } from './ThemeToggle';

export function ConfirmDialog({ title, description, onCancel, onConfirm, confirmLabel = 'Delete' }) {
  const dialog = useRef(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return undefined;
    if (!element.open) element.showModal();
    return () => { if (element.open) element.close(); };
  }, []);
  return <dialog className="confirm-dialog" ref={dialog} aria-labelledby="confirm-title" aria-describedby="confirm-description" onCancel={(event) => { event.preventDefault(); onCancel(); }}>
    <h2 id="confirm-title">{title}</h2><p id="confirm-description">{description}</p>
    <div className="dialog-actions"><button type="button" onClick={onCancel}>Cancel</button><button type="button" className="danger-button" onClick={onConfirm}>{confirmLabel}</button></div>
  </dialog>;
}

export function AuthDialog({ open, onClose, onSuccess, onError }) {
  const dialog = useRef(null);
  const [mode, setMode] = useState('login');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const usernameInput = useRef(null);
  useEffect(() => {
    if (!dialog.current) return;
    if (open && !dialog.current.open) {
      dialog.current.showModal();
      requestAnimationFrame(() => usernameInput.current?.focus());
    }
    if (!open && dialog.current.open) dialog.current.close();
  }, [open]);

  const submit = async (event) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setMessage('');
    try {
      const result = await api.request(`/api/v1/auth/${mode}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password }),
      });
      auth.setToken(result.access_token);
      setPassword('');
      onSuccess(result.user);
    } catch (error) { setMessage(error.message); }
    finally { setBusy(false); }
  };

  const useConfiguredToken = async () => {
    const token = window.prompt('Paste your configured bearer access token. It remains in memory until sign out or reload.');
    if (!token) return;
    auth.setToken(token.trim());
    try {
      await api.request('/api/v1/conversations');
      onSuccess(null);
    } catch (error) { auth.clear(); setMessage(error.message); onError?.(error); }
  };

  return <dialog className="auth-dialog" ref={dialog} aria-labelledby="auth-title" aria-describedby="auth-description" onCancel={(event) => { event.preventDefault(); onClose(); }}>
    <button className="auth-close" type="button" aria-label="Close sign in" onClick={onClose}>×</button>
    <div className="brand-mark" aria-hidden="true">✦</div>
    <h2 id="auth-title">{mode === 'register' ? 'Create your CiteRAG account' : 'Sign in to CiteRAG'}</h2>
    <p className="auth-description" id="auth-description">Access your private documents and chats.</p>
    <div className="auth-modes" role="group" aria-label="Account action">
      <button type="button" aria-pressed={mode === 'login'} onClick={() => { setMode('login'); setMessage(''); }}>Sign in</button>
      <button type="button" aria-pressed={mode === 'register'} onClick={() => { setMode('register'); setMessage('Choose a username and a password with at least 12 characters.'); }}>Create account</button>
    </div>
    <form onSubmit={submit}>
      <label htmlFor="auth-username">Username</label>
      <input ref={usernameInput} id="auth-username" name="username" autoComplete="username" minLength={3} maxLength={32} required value={username} onChange={(event) => setUsername(event.target.value)} />
      <label htmlFor="auth-password">Password</label>
      <input id="auth-password" name="password" type="password" autoComplete={mode === 'register' ? 'new-password' : 'current-password'} minLength={12} maxLength={128} required value={password} onChange={(event) => setPassword(event.target.value)} />
      <p className="auth-message" role="status" aria-live="polite">{message}</p>
      <button className="auth-submit" type="submit" disabled={busy}>{busy ? 'Please wait…' : mode === 'register' ? 'Create account' : 'Sign in'}</button>
    </form>
    <button className="auth-token" type="button" onClick={useConfiguredToken}>Use a configured access token</button>
  </dialog>;
}

export function ConversationList({ conversations, activeId, loading, onOpen, onRename, onDelete }) {
  const [editing, setEditing] = useState(null);
  const [title, setTitle] = useState('');
  const renameInput = useRef(null);
  useEffect(() => { if (editing) renameInput.current?.focus(); }, [editing]);
  const save = async (event) => {
    event.preventDefault();
    if (title.trim()) await onRename(editing, title.trim());
    setEditing(null);
  };
  return <nav className="history" aria-label="Conversation history">
    {loading && conversations.length === 0 ? <p className="muted small" role="status">Loading chats…</p>
      : conversations.length === 0 ? <p className="muted small">No conversations yet.</p>
        : conversations.map((conversation) => <div className={`history-row${activeId === conversation.id ? ' active' : ''}`} key={conversation.id}>
          {editing === conversation.id ? <form className="rename-form" onSubmit={save}>
            <label className="sr-only" htmlFor={`rename-${conversation.id}`}>Conversation name</label>
            <input ref={renameInput} id={`rename-${conversation.id}`} value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} />
            <button type="submit" aria-label="Save conversation name">Save</button>
            <button type="button" aria-label="Cancel rename" onClick={() => setEditing(null)}>Cancel</button>
          </form> : <>
            <button type="button" className="history-item" onClick={() => onOpen(conversation.id)}>{conversation.title || 'Untitled chat'}</button>
            <button type="button" className="icon-action" aria-label={`Rename ${conversation.title}`} onClick={() => { setEditing(conversation.id); setTitle(conversation.title || ''); }}>✎</button>
            <button type="button" className="icon-action" aria-label={`Delete ${conversation.title}`} onClick={() => onDelete(conversation)}>×</button>
          </>}
        </div>)}
  </nav>;
}

export function Sidebar({ open, mobile, onClose, onNewChat, newChatButtonRef, children, theme, onThemeChange, documents, documentError, onDeleteDocument, signedIn }) {
  const closeButton = useRef(null);
  useEffect(() => { if (open && mobile) closeButton.current?.focus(); }, [open, mobile]);
  return <aside id="workspace-sidebar" className={`sidebar${open ? ' open' : ''}`} aria-label="Workspace" aria-hidden={mobile && !open} inert={mobile && !open}>
    <div className="sidebar-brand-row"><div className="brand"><span className="brand-mark" aria-hidden="true">✦</span><span>CiteRAG</span></div>
      {mobile && <button ref={closeButton} type="button" className="icon-action sidebar-close" aria-label="Close sidebar" onClick={onClose}>×</button>}
    </div>
    <button ref={newChatButtonRef} className="new-chat" type="button" onClick={onNewChat}><span aria-hidden="true">＋</span> New chat</button>
    <div className="sidebar-label">Your chats</div>
    {children}
    {signedIn && <DocumentList documents={documents} error={documentError} onDelete={onDeleteDocument} />}
    <div className="sidebar-footer"><ThemeToggle value={theme} onChange={onThemeChange} /><span><span className="status-dot" />CiteRAG workspace</span></div>
  </aside>;
}

