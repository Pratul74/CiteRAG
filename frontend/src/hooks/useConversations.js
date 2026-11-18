import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api/client';

export function useConversations(authVersion) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async (signal) => {
    if (!authVersion) { setItems([]); return []; }
    setLoading(true);
    try {
      const data = await api.request('/api/v1/conversations', { signal });
      setItems(Array.isArray(data) ? data : []);
      setError('');
      return data;
    } catch (requestError) {
      if (requestError.name !== 'AbortError') setError(requestError.message);
      return [];
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [authVersion]);

  useEffect(() => {
    const controller = new AbortController();
    refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  const rename = useCallback(async (id, title) => {
    const updated = await api.request(`/api/v1/conversations/${id}`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }),
    });
    setItems((old) => old.map((item) => item.id === id ? { ...item, title: updated.title } : item));
    return updated;
  }, []);

  const remove = useCallback(async (id) => {
    await api.request(`/api/v1/conversations/${id}`, { method: 'DELETE' });
    setItems((old) => old.filter((item) => item.id !== id));
  }, []);

  return { items, setItems, loading, error, refresh, rename, remove };
}

export function useAsk() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const active = useRef({ controller: null, generation: 0, locked: false });

  const cancel = useCallback(() => {
    active.current.generation += 1;
    active.current.controller?.abort();
    active.current.controller = null;
    active.current.locked = false;
    setLoading(false);
  }, []);

  const ask = useCallback(async ({ question, conversationId, documentIds, idempotencyKey }) => {
    if (active.current.locked) return null;
    active.current.locked = true;
    const generation = ++active.current.generation;
    const controller = new AbortController();
    active.current.controller = controller;
    setLoading(true);
    setError('');
    try {
      const result = await api.request('/api/v1/chat/ask', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify({
          question, top_k: 5, document_ids: documentIds.length ? documentIds : null,
          conversation_id: conversationId, idempotency_key: idempotencyKey,
        }),
      });
      return generation === active.current.generation ? result : null;
    } catch (requestError) {
      if (requestError.name === 'AbortError' || generation !== active.current.generation) return null;
      setError(requestError.message);
      throw requestError;
    } finally {
      if (generation === active.current.generation) {
        active.current.locked = false;
        active.current.controller = null;
        setLoading(false);
      }
    }
  }, []);

  return { ask, cancel, loading, error };
}

export function useDocuments(authVersion) {
  const [documents, setDocuments] = useState([]);
  const [error, setError] = useState('');
  const [refreshVersion, setRefreshVersion] = useState(0);
  const refresh = useCallback(() => setRefreshVersion((value) => value + 1), []);

  useEffect(() => {
    if (!authVersion) { setDocuments([]); return undefined; }
    let cancelled = false;
    let timer;
    let delay = 1200;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const data = await api.request('/api/v1/documents', { signal: controller.signal });
        if (cancelled) return;
        const list = Array.isArray(data) ? data : [];
        setDocuments(list);
        setError('');
        if (list.some((doc) => ['pending', 'processing'].includes(doc.status))) {
          timer = setTimeout(poll, delay);
          delay = Math.min(Math.round(delay * 1.5), 10000);
        }
      } catch (requestError) {
        if (!cancelled && requestError.name !== 'AbortError') {
          setError(requestError.message);
          timer = setTimeout(poll, delay);
          delay = Math.min(Math.round(delay * 1.5), 10000);
        }
      }
    };
    poll();
    return () => { cancelled = true; clearTimeout(timer); controller.abort(); };
  }, [authVersion, refreshVersion]);

  return { documents, error, refresh };
}

export function useUpload(authVersion, onReady) {
  const [progress, setProgress] = useState(null);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [documentId, setDocumentId] = useState(null);

  useEffect(() => {
    if (!authVersion || !documentId || !status || ['ready', 'failed'].includes(status)) return undefined;
    let cancelled = false;
    let timer;
    let delay = 1000;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const result = await api.request(`/api/v1/documents/${documentId}/status`, { signal: controller.signal });
        if (cancelled) return;
        setStatus(result.status);
        if (result.status === 'ready') { onReady(documentId); return; }
        if (result.status === 'failed') { setError(result.error_reason || 'Document processing failed.'); return; }
      } catch (requestError) {
        if (cancelled || requestError.name === 'AbortError') return;
        setError(requestError.message);
        return;
      }
      timer = setTimeout(poll, delay);
      delay = Math.min(Math.round(delay * 1.5), 8000);
    };
    timer = setTimeout(poll, delay);
    return () => { cancelled = true; clearTimeout(timer); controller.abort(); };
  }, [authVersion, documentId, status, onReady]);

  const upload = useCallback(async (file) => {
    setError(''); setStatus('uploading'); setProgress(0); setDocumentId(null);
    const controller = new AbortController();
    try {
      const result = await api.upload(file, setProgress, controller.signal);
      setDocumentId(result.document_id);
      setStatus(result.status || 'pending');
      return result;
    } catch (requestError) {
      if (requestError.name !== 'AbortError') { setError(requestError.message); setStatus('failed'); }
      return null;
    }
  }, []);

  const clear = useCallback(() => { setDocumentId(null); setProgress(null); setStatus(''); setError(''); }, []);
  return { upload, clear, progress, status, error, documentId };
}
