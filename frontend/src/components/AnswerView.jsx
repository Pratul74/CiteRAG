import { useRef, useState } from 'react';

export function SourceCard({ citation }) {
  if (!citation || typeof citation !== 'object') return null;
  const label = [citation.citation || 'Source', citation.page_number ? `p.${citation.page_number}` : '']
    .filter(Boolean).join(' · ');
  return <details className="source-card" data-source-id={citation.source_id}>
    <summary><span>{label}</span></summary>
    <blockquote>{typeof citation.content === 'string' ? citation.content : 'Source excerpt unavailable.'}</blockquote>
  </details>;
}

export function SourceChip({ sourceId, citation, onSelect }) {
  if (!citation || typeof citation !== 'object') return null;
  const label = [citation.citation || `Source ${sourceId}`, citation.page_number ? `p.${citation.page_number}` : '']
    .filter(Boolean).join(' · ');
  return <button className="source-chip" type="button" aria-label={`Show source ${label}`} onClick={() => onSelect(sourceId)}>
    ⌁ {label}
  </button>;
}

export function AnswerView({ message }) {
  const [announcement, setAnnouncement] = useState('');
  const answerRoot = useRef(null);
  const structured = message?.structured;
  const citations = Array.isArray(message?.citations) ? message.citations.filter((citation) => citation && typeof citation === 'object') : [];
  const citationFor = (sourceId) => citations.find((citation) => citation.source_id === sourceId);
  const openSource = (sourceId) => {
    const target = [...(answerRoot.current?.querySelectorAll('details[data-source-id]') || [])]
      .find((element) => element.dataset.sourceId === String(sourceId));
    if (!target) { setAnnouncement('Source excerpt is unavailable.'); return; }
    target.open = true;
    target.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    target.querySelector('summary')?.focus();
  };

  if (!structured || typeof structured !== 'object') return <div className="plain-answer">{message?.content || ''}</div>;
  if (structured.found !== true) return <div className="not-found">{message?.content || "I couldn't find the answer in the uploaded document."}</div>;
  const points = Array.isArray(structured.points) ? structured.points : [];
  const uniqueCitations = citations.filter((citation, index, list) => list.findIndex((item) => item.source_id === citation.source_id) === index);
  return <div className="answer-view" ref={answerRoot}>
    <p className="answer-summary">{typeof structured.summary === 'string' ? structured.summary : ''}</p>
    <ol className="answer-points">
      {points.map((point, index) => {
        if (!point || typeof point !== 'object') return null;
        const sourceIds = Array.isArray(point.source_ids) ? [...new Set(point.source_ids.filter((id) => Number.isInteger(id) && citationFor(id)))] : [];
        return <li className="answer-point" key={`${index}-${String(point.heading || '')}`}>
          <span className="point-number" aria-hidden="true">{index + 1}</span>
          <div className="point-body">
            <h2>{typeof point.heading === 'string' ? point.heading : 'Supporting point'}</h2>
            <p>{typeof point.detail === 'string' ? point.detail : ''}</p>
            {sourceIds.length > 0 && <div className="source-chips" aria-label="Point sources">
              {sourceIds.map((id) => <SourceChip key={id} sourceId={id} citation={citationFor(id)} onSelect={openSource} />)}
            </div>}
          </div>
        </li>;
      })}
    </ol>
    {uniqueCitations.length > 0 && <section className="sources" aria-label="Answer sources">
      <h3>Sources</h3>
      {uniqueCitations.map((citation, index) => <SourceCard key={citation.source_id ?? index} citation={citation} />)}
    </section>}
    <span className="sr-only" aria-live="polite">{announcement}</span>
  </div>;
}

export function MessageList({ messages, onRetry }) {
  return <div className="messages" aria-live="polite" aria-relevant="additions text">
    {messages.map((message, index) => <article className={`message ${message.role}${message.loading ? ' loading' : ''}`} key={message.id || `${message.role}-${index}`}>
      <div className="avatar" aria-hidden="true">{message.role === 'assistant' ? '✦' : 'You'}</div>
      <div className="bubble">
        {message.loading ? <p className="loading-copy" role="status">Thinking…</p> : message.role === 'assistant'
          ? <AnswerView message={message} />
          : <p className="plain-answer">{message.content}</p>}
        {message.failed && <div className="ask-error" role="alert">
          <p>{message.error}</p>
          <button type="button" onClick={() => onRetry(message.retry)}>Retry question</button>
        </div>}
      </div>
    </article>)}
  </div>;
}
