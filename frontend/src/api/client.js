/** @typedef {{code?: string, message: string, status?: number}} ApiErrorShape */

let accessToken = null;

export const auth = {
  setToken(token) { accessToken = token || null; },
  clear() { accessToken = null; },
  hasToken() { return Boolean(accessToken); },
};

const friendlyErrors = {
  upstream_timeout: 'The answer took too long. You can retry this question.',
  upstream_rate_limited: 'The answer service is busy. Please try again shortly.',
  upstream_failure: 'The answer service is temporarily unavailable.',
  invalid_model_output: 'The answer could not be validated. Please retry.',
  invalid_credentials: 'Username or password is incorrect.',
  account_exists: 'That username is unavailable.',
};

export class ApiError extends Error {
  /** @param {string} message @param {{code?: string, status?: number, retryAfter?: string|null}} options */
  constructor(message, options = {}) {
    super(message);
    this.name = 'ApiError';
    this.code = options.code || 'request_failed';
    this.status = options.status || 0;
    this.retryAfter = options.retryAfter || null;
  }
}

function makeHeaders(headers = {}) {
  const result = new Headers(headers);
  if (accessToken) result.set('Authorization', `Bearer ${accessToken}`);
  return result;
}

async function readResponse(response) {
  const payload = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const code = typeof detail === 'object' ? detail?.code : undefined;
    const message = friendlyErrors[code] || (typeof detail === 'object' ? detail?.message : detail) || 'Something went wrong. Please try again.';
    throw new ApiError(message, { code, status: response.status, retryAfter: response.headers.get('Retry-After') });
  }
  return payload;
}

export const api = {
  /** @param {string} path @param {RequestInit} [options] */
  async request(path, options = {}) {
    try {
      const response = await fetch(path, { ...options, headers: makeHeaders(options.headers) });
      return await readResponse(response);
    } catch (error) {
      if (error?.name === 'AbortError') throw error;
      if (error instanceof ApiError) throw error;
      throw new ApiError('Could not reach CiteRAG. Check your connection and try again.', { code: 'network_error' });
    }
  },

  /** @param {File} file @param {(percent: number) => void} onProgress @param {AbortSignal} [signal] */
  upload(file, onProgress, signal) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/v1/documents/upload');
      if (accessToken) xhr.setRequestHeader('Authorization', `Bearer ${accessToken}`);
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(Math.round(event.loaded / event.total * 100));
      };
      xhr.onload = () => {
        const response = {
          ok: xhr.status >= 200 && xhr.status < 300,
          status: xhr.status,
          headers: { get: (name) => xhr.getResponseHeader(name) },
          json: async () => JSON.parse(xhr.responseText || 'null'),
        };
        readResponse(response).then(resolve, reject);
      };
      xhr.onerror = () => reject(new ApiError('Upload failed. Check your connection and try again.', { code: 'network_error' }));
      xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
      if (signal) {
        if (signal.aborted) { xhr.abort(); return; }
        signal.addEventListener('abort', () => xhr.abort(), { once: true });
      }
      const body = new FormData();
      body.append('file', file);
      xhr.send(body);
    });
  },
};
