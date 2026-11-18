import { useRef } from 'react';

export function Composer({ disabled, onSubmit, onUpload, value, onChange }) {
  const input = useRef(null);
  const file = useRef(null);
  const submit = (event) => {
    event.preventDefault();
    const question = value.trim();
    if (!question || disabled) return;
    onSubmit(question);
    onChange('');
    if (input.current) input.current.style.height = 'auto';
  };
  const onKeyDown = (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  };
  return <div className="composer-wrap">
    <form className="composer" onSubmit={submit}>
      <input ref={file} type="file" accept=".pdf,.txt,.md,.markdown" hidden aria-label="Choose a document" onChange={(event) => {
        const chosen = event.target.files?.[0];
        if (chosen) onUpload(chosen);
        event.target.value = '';
      }} />
      <button type="button" className="attach-button" aria-label="Upload document" onClick={() => file.current?.click()} disabled={disabled}>＋</button>
      <textarea ref={input} rows={1} value={value} aria-label="Question" placeholder="Ask anything about your document…"
        onChange={(event) => { onChange(event.target.value); event.target.style.height = 'auto'; event.target.style.height = `${Math.min(event.target.scrollHeight, 160)}px`; }}
        onKeyDown={onKeyDown} />
      <button type="submit" className="send-button" aria-label="Send question" disabled={disabled || !value.trim()}>↑</button>
    </form>
    <div className="composer-hint">CiteRAG can make mistakes. Check important information against the source.</div>
  </div>;
}
