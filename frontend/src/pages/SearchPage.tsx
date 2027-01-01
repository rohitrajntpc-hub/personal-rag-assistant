import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Search as SearchIcon, FileText, MessageSquare } from 'lucide-react';
import { api } from '@/api/client';
import type { CollectionItem, DocumentListResponse, SearchResponse } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { DocumentPreviewDialog } from '@/components/documents/DocumentPreviewDialog';

/** Render snippet containing <mark>...</mark> without dangerouslySetInnerHTML (XSS-safe). */
function HighlightedSnippet({ snippet }: { snippet: string }) {
  const parts = snippet.split(/(<mark>.*?<\/mark>)/g);
  return (
    <p className="mt-2 text-sm leading-relaxed text-foreground">
      {parts.map((part, i) => {
        if (part.startsWith('<mark>') && part.endsWith('</mark>')) {
          return <mark key={i}>{part.slice(6, -7)}</mark>;
        }
        return <React.Fragment key={i}>{part}</React.Fragment>;
      })}
    </p>
  );
}

interface HistoryItem {
  query: string;
  mode: string;
  created_at: string;
}

export function SearchPage() {
  const navigate = useNavigate();
  const [input, setInput] = useState('');
  const [submittedQuery, setSubmittedQuery] = useState('');
  const [mode, setMode] = useState('hybrid');
  const [documentId, setDocumentId] = useState('');
  const [collectionId, setCollectionId] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [previewDocId, setPreviewDocId] = useState<string | null>(null);

  const { data: docsData } = useQuery({
    queryKey: ['documents', 'search-filter-list'],
    queryFn: () => api<DocumentListResponse>('/api/documents?page=1&page_size=100'),
  });
  const { data: collections = [] } = useQuery({
    queryKey: ['collections'],
    queryFn: () => api<CollectionItem[]>('/api/collections'),
  });
  const { data: history = [] } = useQuery({
    queryKey: ['search-history'],
    queryFn: () => api<HistoryItem[]>('/api/search/history'),
  });

  const { data, isFetching, error } = useQuery({
    queryKey: ['search', submittedQuery, mode, documentId, collectionId, dateFrom, dateTo],
    queryFn: () => {
      const params = new URLSearchParams({ q: submittedQuery, mode, limit: '25' });
      if (documentId) params.set('document_id', documentId);
      if (collectionId) params.set('collection_id', collectionId);
      if (dateFrom) params.set('date_from', new Date(dateFrom).toISOString());
      if (dateTo) params.set('date_to', new Date(`${dateTo}T23:59:59`).toISOString());
      return api<SearchResponse>(`/api/search?${params.toString()}`);
    },
    enabled: submittedQuery.trim().length > 0,
  });

  const runSearch = (q: string, nextMode?: string) => {
    setInput(q);
    if (nextMode) setMode(nextMode);
    setSubmittedQuery(q.trim());
  };

  const recentQueries: string[] = [];
  for (const h of history) {
    if (!recentQueries.includes(h.query)) recentQueries.push(h.query);
    if (recentQueries.length >= 8) break;
  }

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Search</h1>
        <p className="text-sm text-muted-foreground">Hybrid semantic + keyword search across passages in your documents.</p>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          runSearch(input);
        }}
        className="space-y-3"
      >
        <div className="flex gap-2">
          <div className="relative flex-1">
            <SearchIcon className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
            <Input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Search exact terms or describe what you're looking for… (English / हिंदी)"
              className="pl-9"
              data-testid="search-input"
            />
          </div>
          <Button type="submit" disabled={!input.trim()} data-testid="search-submit">
            Search
          </Button>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-5 text-xs">
          <div className="space-y-1">
            <label className="text-muted-foreground">Mode</label>
            <Select value={mode} onChange={(e) => setMode(e.target.value)} data-testid="search-mode-select">
              <option value="hybrid">Hybrid (best)</option>
              <option value="semantic">Semantic</option>
              <option value="keyword">Keyword</option>
            </Select>
          </div>
          <div className="space-y-1">
            <label className="text-muted-foreground">Document</label>
            <Select value={documentId} onChange={(e) => setDocumentId(e.target.value)}>
              <option value="">All documents</option>
              {(docsData?.items || []).map((d) => (
                <option key={d.id} value={d.id}>
                  {d.filename}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1">
            <label className="text-muted-foreground">Collection</label>
            <Select value={collectionId} onChange={(e) => setCollectionId(e.target.value)}>
              <option value="">All collections</option>
              {collections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1">
            <label className="text-muted-foreground">Uploaded from</label>
            <Input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="h-10 text-xs" />
          </div>
          <div className="space-y-1">
            <label className="text-muted-foreground">Uploaded to</label>
            <Input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="h-10 text-xs" />
          </div>
        </div>
      </form>

      {recentQueries.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-muted-foreground">Recent:</span>
          {recentQueries.map((q) => (
            <button
              key={q}
              type="button"
              onClick={() => runSearch(q)}
              className="rounded-full bg-muted px-2.5 py-1 text-xs text-muted-foreground hover:bg-accent-soft hover:text-accent"
            >
              {q}
            </button>
          ))}
        </div>
      )}

      {isFetching && <p className="text-sm text-muted-foreground">Searching…</p>}
      {error && <p className="text-sm text-danger">{(error as Error).message}</p>}

      {data && !isFetching && (
        <div className="space-y-3" data-testid="search-results">
          <p className="text-xs text-muted-foreground">
            {data.total} result{data.total === 1 ? '' : 's'} for “{data.query}” ({data.mode}, {data.took_ms} ms)
          </p>
          {data.results.length === 0 ? (
            <div className="rounded-md border border-border py-10 text-center text-sm text-muted-foreground">
              No passages matched. Try fewer keywords, switch to semantic mode, or upload related documents.
            </div>
          ) : (
            data.results.map((r) => (
              <div key={r.chunk_id} className="rounded-md border border-border bg-background p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <FileText className="h-4 w-4 shrink-0 text-accent" />
                    <span className="truncate text-sm font-semibold">{r.filename}</span>
                    <Badge>Page {r.page_number}</Badge>
                  </div>
                  <span className="text-xs text-muted-foreground">score {r.score.toFixed(2)}</span>
                </div>
                <HighlightedSnippet snippet={r.snippet} />
                <div className="mt-3 flex items-center gap-3">
                  <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setPreviewDocId(r.document_id)}>
                    Open document
                  </Button>
                  <Button
                    variant="link"
                    size="sm"
                    className="h-auto p-0 text-xs"
                    onClick={() => navigate('/chat', { state: { initialPrompt: data.query } })}
                  >
                    <MessageSquare className="h-3 w-3" /> Ask in chat
                  </Button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      <DocumentPreviewDialog
        documentId={previewDocId}
        open={Boolean(previewDocId)}
        onOpenChange={(open) => {
          if (!open) setPreviewDocId(null);
        }}
      />
    </div>
  );
}
