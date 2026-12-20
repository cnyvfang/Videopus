export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { ...options, headers: { 'Content-Type': 'application/json', 'X-Videopus-Client': 'workbench', ...options.headers } });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new Error('Cannot connect to the local server. Start python -m videopus.web.server and retry.');
  }
  const value = await response.json().catch(error => {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new Error('The server did not return valid JSON. Check the local service.');
  });
  if (!response.ok) throw new Error(value.error || `Request failed (${response.status})`);
  return value as T;
}

export function uploadVideo(file: File, signal: AbortSignal, onProgress: (value: number) => void): Promise<{ upload_id: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    if (signal.aborted) { reject(new DOMException('Upload cancelled', 'AbortError')); return; }
    signal.addEventListener('abort', abort, { once: true });
    xhr.open('POST', '/api/uploads');
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name));
    xhr.setRequestHeader('X-Videopus-Client', 'workbench');
    xhr.upload.onprogress = event => { if (event.lengthComputable) onProgress(Math.round(event.loaded / event.total * 100)); };
    xhr.onload = () => {
      try {
        const value = JSON.parse(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300) resolve(value);
        else reject(new Error(value.error || 'Video upload failed.'));
      } catch { reject(new Error('The upload endpoint did not return a valid result.')); }
    };
    xhr.onerror = () => reject(new Error('Video upload failed. Check the local server connection.'));
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
    xhr.onloadend = () => signal.removeEventListener('abort', abort);
    xhr.send(file);
  });
}

export function downloadJson(data: unknown, name: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a'); a.href = url; a.download = name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
