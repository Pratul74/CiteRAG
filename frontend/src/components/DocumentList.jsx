/* eslint-disable jsx-a11y/no-noninteractive-tabindex -- axe requires keyboard focus for scrollable regions. */
export function DocumentList({ documents, error, onDelete }) {
  return <section className="document-section" aria-labelledby="documents-heading" tabIndex={0}>
    <h2 id="documents-heading">Documents</h2>
    {error && <p role="status" className="error-text">{error}</p>}
    {documents.length === 0 ? <p className="muted small">No documents uploaded yet.</p> : <ul className="document-list">
      {documents.map((document) => <li key={document.document_id}>
        <span className="document-name" title={document.filename}>{document.filename}</span>
        <span className={`status-pill status-${document.status}`}>{document.status}</span>
        <button type="button" className="icon-action" aria-label={`Delete ${document.filename}`} onClick={() => onDelete(document)}>×</button>
      </li>)}
    </ul>}
  </section>;
}
