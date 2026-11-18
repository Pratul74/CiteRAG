export function UploadPanel({ progress, status, error, filename, onClear }) {
  if (!status && !error) return null;
  const percent = typeof progress === 'number' ? progress : 0;
  return <section className="upload-panel" aria-label="Document upload" aria-live="polite">
    <div className="upload-heading"><strong>{filename || 'Document'}</strong><span>{error ? 'Failed' : status === 'uploading' ? `Uploading ${percent}%` : status}</span></div>
    {status === 'uploading' && <progress max="100" value={percent} aria-label={`Upload progress ${percent}%`} />}
    {error && <p className="error-text" role="alert">{error}</p>}
    {!error && status && <p className="status-text">{status === 'ready' ? 'Ready to use in chat.' : status === 'uploading' ? 'Sending file securely…' : 'Processing document…'}</p>}
    {(status === 'ready' || error) && <button type="button" className="text-button" onClick={onClear}>Dismiss</button>}
  </section>;
}
