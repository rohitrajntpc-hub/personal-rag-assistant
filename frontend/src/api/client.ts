import { useAuthStore } from '@/stores/authStore';
import type { Citation, TokenPair } from '@/lib/types';

const API_BASE = import.meta.env.VITE_API_URL || '';

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

function extractDetail(body: any, fallback: string): string {
  if (!body) return fallback;
  if (typeof body.detail === 'string') return body.detail;
  if (body.detail && typeof body.detail === 'object') {
    return body.detail.message || body.detail.detail || JSON.stringify(body.detail);
  }
  return fallback;
}

type AuthSnapshot = ReturnType<typeof useAuthStore.getState>;
let refreshing: { token: string; promise: Promise<boolean> } | null = null;

async function refreshAccessToken(refreshToken: string, sessionVersion: number): Promise<boolean> {
  const stillCurrent = () => {
    const state = useAuthStore.getState();
    return state.sessionVersion === sessionVersion && state.refreshToken === refreshToken;
  };
  try {
    const res = await fetch(`${API_BASE}/api/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (res.status === 401 || res.status === 403) {
      // Only definitively rejected credentials should clear local tokens;
      // transient 5xx from the proxy/backend must not force a logout.
      if (stillCurrent()) useAuthStore.getState().clearAuth();
      return false;
    }
    if (!res.ok) {
      return false;
    }
    const pair: TokenPair = await res.json();
    if (!stillCurrent()) return false;
    useAuthStore.getState().setTokens(pair);
    return true;
  } catch {
    return false;
  }
}

async function refreshForRequest(session: AuthSnapshot): Promise<boolean> {
  const current = useAuthStore.getState();
  if (current.sessionVersion !== session.sessionVersion) return false;
  if (!current.refreshToken) {
    if (current.accessToken) current.clearAuth();
    return false;
  }
  if (current.accessToken !== session.accessToken) return true;
  if (refreshing?.token !== current.refreshToken) {
    const token = current.refreshToken;
    const promise = refreshAccessToken(token, current.sessionVersion).finally(() => {
      if (refreshing?.promise === promise) refreshing = null;
    });
    refreshing = { token, promise };
  }
  return await refreshing.promise && useAuthStore.getState().sessionVersion === session.sessionVersion;
}

export async function api<T = any>(
  path: string,
  options: RequestInit = {},
  retry = true,
): Promise<T> {
  const session = useAuthStore.getState();
  const token = session.accessToken;
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has('Content-Type') && options.body) {
    headers.set('Content-Type', 'application/json');
  }
  if (token) headers.set('Authorization', `Bearer ${token}`);

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (res.status === 401 && retry && !path.startsWith('/api/auth/login') && !path.startsWith('/api/auth/register')) {
    if (await refreshForRequest(session)) {
      return api<T>(path, options, false);
    }
  }

  if (!res.ok) {
    let body: any = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    throw new ApiError(res.status, extractDetail(body, `Request failed (${res.status})`), body?.detail);
  }

  if (res.status === 204) return undefined as T;
  return res.json();
}

export async function downloadProtectedFile(path: string, filename: string): Promise<void> {
  const session = useAuthStore.getState();
  const token = session.accessToken;
  const headers = new Headers();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  let res = await fetch(`${API_BASE}${path}`, { headers });
  if (res.status === 401) {
    if (await refreshForRequest(session)) {
      const retryHeaders = new Headers();
      const nextToken = useAuthStore.getState().accessToken;
      if (nextToken) retryHeaders.set('Authorization', `Bearer ${nextToken}`);
      res = await fetch(`${API_BASE}${path}`, { headers: retryHeaders });
    }
  }
  if (!res.ok) throw new ApiError(res.status, `Download failed (${res.status})`);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function uploadDocument(
  file: File,
  opts: { collectionId?: string; chunkSize?: number; chunkOverlap?: number },
  onProgress: (pct: number) => void,
  retry = true,
): Promise<any> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE}/api/documents/upload`);
    const session = useAuthStore.getState();
    const token = session.accessToken;
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    const form = new FormData();
    form.append('file', file);
    if (opts.collectionId) form.append('collection_id', opts.collectionId);
    if (opts.chunkSize) form.append('chunk_size', String(opts.chunkSize));
    if (opts.chunkOverlap !== undefined) form.append('chunk_overlap', String(opts.chunkOverlap));

    xhr.onload = async () => {
      let body: any = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        body = null;
      }
      if (xhr.status === 401 && retry && await refreshForRequest(session)) {
        uploadDocument(file, opts, onProgress, false).then(resolve, reject);
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body);
      } else {
        reject(new ApiError(xhr.status, extractDetail(body, 'Upload failed'), body?.detail));
      }
    };
    xhr.timeout = 5 * 60 * 1000;
    xhr.ontimeout = () => reject(new Error('Upload timed out. Please try again.'));
    xhr.onabort = () => reject(new Error('Upload was cancelled'));
    xhr.onerror = () => reject(new Error('Network error during upload'));
    xhr.send(form);
  });
}

export interface StreamCallbacks {
  onMeta?: (data: { conversation_id: string; message_id: string }) => void;
  onCitations?: (citations: Citation[]) => void;
  onToken?: (delta: string) => void;
  onVerification?: (data: any) => void;
  onProgress?: (stage: ChatStreamStage) => void;
  onDone?: (data: { message_id: string; conversation_id: string; model: string; used_fallback: boolean; fallback_reason?: string; follow_ups: string[]; used_memories?: any[]; graph_facts?: string[] }) => void;
  onError?: (message: string) => void;
}

const CHAT_STREAM_STAGES = ['loading_search_model', 'waiting_for_model', 'retrying_provider', 'retrying_after_rate_limit'] as const;
export type ChatStreamStage = (typeof CHAT_STREAM_STAGES)[number];

export async function streamChat(
  body: { message?: string; conversation_id?: string; document_ids?: string[]; provider?: string },
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
  endpoint: '/api/chat/stream' | '/api/chat/regenerate' = '/api/chat/stream',
  retry = true,
): Promise<void> {
  const session = useAuthStore.getState();
  const token = session.accessToken;
  const res = await fetch(`${API_BASE}${endpoint}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
    signal,
  });

  if (res.status === 401 && retry && await refreshForRequest(session)) {
    return streamChat(body, callbacks, signal, endpoint, false);
  }

  if (!res.ok || !res.body) {
    let msg = `Chat request failed (${res.status})`;
    try {
      const err = await res.json();
      msg = extractDetail(err, msg);
    } catch {
      // ignore JSON parse errors
    }
    throw new ApiError(res.status, msg);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let terminal = false;

  const handleEvent = (raw: string) => {
    let ev = 'message';
    const dataLines: string[] = [];
    for (const line of raw.split('\n')) {
      if (line.startsWith('event:')) ev = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
    }
    const dataStr = dataLines.join('\n');
    if (!dataStr) return;
    let data: any;
    try {
      data = JSON.parse(dataStr);
    } catch {
      return;
    }
    if (ev === 'meta') callbacks.onMeta?.(data);
    else if (ev === 'citations') callbacks.onCitations?.(data);
    else if (ev === 'token') callbacks.onToken?.(data.delta ?? '');
    else if (ev === 'verification') callbacks.onVerification?.(data);
    else if (ev === 'progress' && CHAT_STREAM_STAGES.includes(data.stage)) {
      callbacks.onProgress?.(data.stage);
    } else if (ev === 'done') {
      terminal = true;
      callbacks.onDone?.(data);
    } else if (ev === 'error') {
      terminal = true;
      callbacks.onError?.(data.message ?? 'Streaming error');
    }
  };

  try {
    while (!terminal) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        if (buffer.trim()) handleEvent(buffer);
        if (!terminal) callbacks.onError?.('The chat stream ended early. Please try again.');
        return;
      }
      buffer += decoder.decode(value, { stream: true });
      buffer = buffer.replace(/\r\n/g, '\n');
      const parts = buffer.split('\n\n');
      buffer = parts.pop() || '';
      for (const part of parts) {
        if (part.trim()) handleEvent(part);
        if (terminal) break;
      }
    }
  } finally {
    if (terminal) void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
