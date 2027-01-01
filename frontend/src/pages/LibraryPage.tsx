import React, { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Upload,
  FileText,
  RefreshCw,
  Trash2,
  Eye,
  FolderPlus,
  Folder,
  MoreHorizontal,
  Pencil,
} from 'lucide-react';
import { api, uploadDocument } from '@/api/client';
import type { CollectionItem, DocumentItem, DocumentListResponse } from '@/lib/types';
import { formatBytes, formatDate } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { DocumentPreviewDialog } from '@/components/documents/DocumentPreviewDialog';
import { useToast } from '@/components/ui/toast';
import { useAuthStore } from '@/stores/authStore';

interface UploadTask {
  id: string;
  name: string;
  progress: number;
  status: 'uploading' | 'done' | 'error';
  error?: string;
}

const STATUS_LABELS: Record<string, string> = {
  queued: 'Queued',
  processing: 'Processing',
  ready: 'Ready',
  failed: 'Failed',
};

export function LibraryPage() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { user } = useAuthStore();
  const prefs = (user?.profile?.preferences || {}) as Record<string, number>;

  const [dragOver, setDragOver] = useState(false);
  const [uploads, setUploads] = useState<UploadTask[]>([]);
  const [search, setSearch] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [collectionFilter, setCollectionFilter] = useState('');
  const [uploadCollection, setUploadCollection] = useState('');
  const [chunkSize, setChunkSize] = useState(Number(prefs.chunk_size) || 1000);
  const [chunkOverlap, setChunkOverlap] = useState(Number(prefs.chunk_overlap) || 150);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [newCollectionName, setNewCollectionName] = useState('');
  const [previewId, setPreviewId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const { data: collections = [] } = useQuery({
    queryKey: ['collections'],
    queryFn: () => api<CollectionItem[]>('/api/collections'),
  });

  const { data: docData, isLoading } = useQuery({
    queryKey: ['documents', search, statusFilter, collectionFilter],
    queryFn: () => {
      const params = new URLSearchParams({ page: '1', page_size: '100' });
      if (search) params.set('q', search);
      if (statusFilter) params.set('status', statusFilter);
      if (collectionFilter) params.set('collection_id', collectionFilter);
      return api<DocumentListResponse>(`/api/documents?${params.toString()}`);
    },
    refetchInterval: (query) => {
      const d = query.state.data as DocumentListResponse | undefined;
      const active = d?.items.some((x) => x.status === 'queued' || x.status === 'processing');
      return active ? 2500 : false;
    },
  });
  const docs = docData?.items || [];

  const invalidateDocs = () => {
    queryClient.invalidateQueries({ queryKey: ['documents'] });
    queryClient.invalidateQueries({ queryKey: ['collections'] });
    queryClient.invalidateQueries({ queryKey: ['stats-overview'] });
  };

  const createCollection = useMutation({
    mutationFn: (name: string) =>
      api('/api/collections', { method: 'POST', body: JSON.stringify({ name, description: '' }) }),
    onSuccess: () => {
      setNewCollectionName('');
      queryClient.invalidateQueries({ queryKey: ['collections'] });
      toast('Collection created', 'success');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const deleteCollection = useMutation({
    mutationFn: (id: string) => api(`/api/collections/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      setCollectionFilter('');
      invalidateDocs();
      toast('Collection removed. Documents were kept.', 'info');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const deleteDoc = useMutation({
    mutationFn: (id: string) => api(`/api/documents/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      invalidateDocs();
      toast('Document removed from library.', 'info');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const reprocessDoc = useMutation({
    mutationFn: (id: string) => api(`/api/documents/${id}/reprocess`, { method: 'POST' }),
    onSuccess: () => {
      invalidateDocs();
      toast('Reprocessing started.', 'success');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const handleFiles = async (files: FileList | File[]) => {
    const list = Array.from(files);
    for (const file of list) {
      const taskId = `${Date.now()}-${Math.random()}`;
      setUploads((prev) => [{ id: taskId, name: file.name, progress: 0, status: 'uploading' }, ...prev]);
      try {
        const safeChunkSize = Math.min(8000, Math.max(200, Math.round(Number(chunkSize) || 1000)));
        const safeChunkOverlap = Math.min(4000, Math.max(0, Math.round(Number(chunkOverlap) || 0)));
        await uploadDocument(
          file,
          {
            collectionId: uploadCollection || undefined,
            chunkSize: safeChunkSize,
            chunkOverlap: Math.min(safeChunkOverlap, safeChunkSize - 1),
          },
          (pct) => {
            setUploads((prev) => prev.map((t) => (t.id === taskId ? { ...t, progress: pct } : t)));
          },
        );
        setUploads((prev) => prev.map((t) => (t.id === taskId ? { ...t, progress: 100, status: 'done' } : t)));
        invalidateDocs();
      } catch (e: any) {
        const msg = e?.message || 'Upload failed';
        setUploads((prev) => prev.map((t) => (t.id === taskId ? { ...t, status: 'error', error: msg } : t)));
        toast(`${file.name}: ${msg}`, 'error');
      }
    }
  };

  const clearFinishedUploads = () => {
    setUploads((prev) => prev.filter((t) => t.status === 'uploading'));
  };

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Library</h1>
          <p className="text-sm text-muted-foreground">
            Upload PDF, DOCX, TXT, Markdown, CSV or XLSX files (up to 25 MB each).
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => { invalidateDocs(); toast('Refreshed'); }}>
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </Button>
      </div>

      {/* Collections bar */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setCollectionFilter('')}
            className={`rounded-full px-3 py-1 text-xs font-semibold ${!collectionFilter ? 'bg-accent text-accent-foreground' : 'bg-muted text-muted-foreground'}`}
          >
            All documents
          </button>
          {collections.map((c) => (
            <div key={c.id} className="group inline-flex items-center">
              <button
                type="button"
                onClick={() => setCollectionFilter(c.id === collectionFilter ? '' : c.id)}
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${
                  collectionFilter === c.id ? 'bg-accent text-accent-foreground' : 'bg-muted text-foreground hover:bg-muted/70'
                }`}
              >
                <Folder className="h-3 w-3" /> {c.name} ({c.document_count})
              </button>
              {collectionFilter === c.id && (
                <button
                  type="button"
                  aria-label={`Delete collection ${c.name}`}
                  onClick={() => {
                    if (window.confirm(`Remove collection "${c.name}"? Documents inside will NOT be deleted.`)) {
                      deleteCollection.mutate(c.id);
                    }
                  }}
                  className="ml-1 text-xs text-danger hover:underline"
                >
                  Remove
                </button>
              )}
            </div>
          ))}
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (newCollectionName.trim()) createCollection.mutate(newCollectionName.trim());
          }}
          className="flex max-w-sm items-center gap-2"
        >
          <Input
            value={newCollectionName}
            onChange={(e) => setNewCollectionName(e.target.value)}
            placeholder="New collection name"
            className="h-8 text-xs"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={!newCollectionName.trim() || createCollection.isPending}>
            <FolderPlus className="h-3.5 w-3.5" /> Add
          </Button>
        </form>
      </div>

      {/* Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          handleFiles(e.dataTransfer.files);
        }}
        className={`rounded-lg border-2 border-dashed p-6 text-center transition-colors duration-fast ${
          dragOver ? 'border-accent bg-accent-soft' : 'border-border bg-surface'
        }`}
        data-testid="upload-dropzone"
      >
        <Upload className="mx-auto h-6 w-6 text-accent" />
        <p className="mt-2 text-sm font-semibold">Drag & drop files here, or browse</p>
        <p className="text-xs text-muted-foreground">Files are deduplicated by content hash and processed into embeddings.</p>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          accept=".pdf,.docx,.txt,.md,.csv,.xlsx"
          data-testid="library-file-input"
          onChange={(e) => {
            if (e.target.files) handleFiles(e.target.files);
            e.target.value = '';
          }}
        />
        <div className="mt-4 flex flex-wrap items-center justify-center gap-3">
          <Button size="sm" onClick={() => fileInputRef.current?.click()} data-testid="browse-files-button">
            Choose files
          </Button>
          <Select
            value={uploadCollection}
            onChange={(e) => setUploadCollection(e.target.value)}
            className="w-48"
            aria-label="Upload into collection"
          >
            <option value="">No collection</option>
            {collections.map((c) => (
              <option key={c.id} value={c.id}>
                Into: {c.name}
              </option>
            ))}
          </Select>
          <button type="button" onClick={() => setShowAdvanced(!showAdvanced)} className="text-xs text-accent hover:underline">
            Chunk settings {showAdvanced ? '▲' : '▼'}
          </button>
        </div>
        {showAdvanced && (
          <div className="mt-4 flex flex-wrap items-center justify-center gap-4 text-xs">
            <label className="flex items-center gap-2">
              Chunk size
              <Input
                type="number"
                min={200}
                max={8000}
                value={chunkSize}
                onChange={(e) => setChunkSize(Number(e.target.value))}
                className="h-8 w-24"
              />
            </label>
            <label className="flex items-center gap-2">
              Overlap
              <Input
                type="number"
                min={0}
                max={4000}
                value={chunkOverlap}
                onChange={(e) => setChunkOverlap(Number(e.target.value))}
                className="h-8 w-24"
              />
            </label>
          </div>
        )}
      </div>

      {/* Upload tasks */}
      {uploads.length > 0 && (
        <div className="rounded-md border border-border p-4 space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold">Recent uploads</p>
            <button type="button" onClick={clearFinishedUploads} className="text-xs text-muted-foreground hover:text-foreground">
              Clear finished
            </button>
          </div>
          {uploads.slice(0, 6).map((t) => (
            <div key={t.id} className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="truncate max-w-md">{t.name}</span>
                <span className={t.status === 'error' ? 'text-danger' : 'text-muted-foreground'}>
                  {t.status === 'uploading' ? `${t.progress}%` : t.status === 'done' ? 'Uploaded — processing in background' : t.error}
                </span>
              </div>
              {t.status === 'uploading' && (
                <div className="h-1 w-full bg-muted">
                  <div className="h-1 bg-accent transition-all duration-fast" style={{ width: `${t.progress}%` }} />
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setSearch(searchInput.trim());
          }}
          className="flex flex-1 min-w-[200px] items-center gap-2"
        >
          <Input
            value={searchInput}
            onChange={(e) => {
              setSearchInput(e.target.value);
              if (!e.target.value) setSearch('');
            }}
            placeholder="Filter by filename…"
            data-testid="library-search-input"
          />
          <Button variant="secondary" size="sm" type="submit">
            Filter
          </Button>
        </form>
        <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="w-40" aria-label="Filter by status">
          <option value="">All statuses</option>
          <option value="ready">Ready</option>
          <option value="queued">Queued</option>
          <option value="processing">Processing</option>
          <option value="failed">Failed</option>
        </Select>
      </div>

      {/* Document table/list */}
      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading library…</p>
      ) : docs.length === 0 ? (
        <div className="rounded-md border border-border py-12 text-center text-sm text-muted-foreground">
          No documents found. Upload your first file above to start asking questions.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full text-left text-sm">
            <thead className="bg-surface text-xs text-muted-foreground">
              <tr>
                <th className="px-4 py-3 font-semibold">Name</th>
                <th className="px-4 py-3 font-semibold">Status</th>
                <th className="px-4 py-3 font-semibold">Size / Pages</th>
                <th className="px-4 py-3 font-semibold">Uploaded</th>
                <th className="px-4 py-3 text-right font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((doc: DocumentItem) => (
                <tr key={doc.id} className="border-t border-border hover:bg-surface/60" data-testid={`doc-row-${doc.filename}`}>
                  <td className="px-4 py-3 max-w-xs">
                    <button
                      type="button"
                      onClick={() => setPreviewId(doc.id)}
                      className="flex items-center gap-2 text-left font-semibold text-foreground hover:text-accent"
                    >
                      <FileText className="h-4 w-4 shrink-0 text-accent" />
                      <span className="truncate">{doc.filename}</span>
                    </button>
                    {doc.error_message && <p className="mt-1 text-xs text-danger">{doc.error_message}</p>}
                  </td>
                  <td className="px-4 py-3">
                    <Badge variant={doc.status === 'ready' ? 'accent' : doc.status === 'failed' ? 'danger' : 'default'}>
                      {STATUS_LABELS[doc.status] || doc.status}
                    </Badge>
                  </td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">
                    {formatBytes(doc.size_bytes)} · {doc.page_count} pg
                  </td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">{formatDate(doc.created_at)}</td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1">
                      <Button variant="ghost" size="sm" onClick={() => setPreviewId(doc.id)} title="Preview chunks">
                        <Eye className="h-3.5 w-3.5" />
                      </Button>
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="ghost" size="sm" aria-label={`Actions for ${doc.filename}`}>
                            <MoreHorizontal className="h-4 w-4" />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          <DropdownMenuItem
                            onClick={async () => {
                              const name = window.prompt('Rename document (extension kept automatically)', doc.filename);
                              if (name && name.trim() && name !== doc.filename) {
                                try {
                                  await api(`/api/documents/${doc.id}`, { method: 'PATCH', body: JSON.stringify({ filename: name.trim() }) });
                                  invalidateDocs();
                                  toast('Renamed', 'success');
                                } catch (e: any) {
                                  toast(e.message, 'error');
                                }
                              }
                            }}
                          >
                            <Pencil className="h-3.5 w-3.5" /> Rename
                          </DropdownMenuItem>
                          <DropdownMenuItem onClick={() => reprocessDoc.mutate(doc.id)}>
                            <RefreshCw className="h-3.5 w-3.5" /> Reprocess
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onClick={async () => {
                              const col = window.prompt(
                                `Enter collection name to assign (or blank for none). Existing: ${collections.map((c) => c.name).join(', ') || 'none'}`,
                                '',
                              );
                              if (col === null) return;
                              const match = collections.find((c) => c.name.toLowerCase() === col.trim().toLowerCase());
                              if (col.trim() && !match) {
                                toast('Collection not found. Create it first above.', 'error');
                                return;
                              }
                              try {
                                const suffix = match ? `?collection_id=${match.id}` : '';
                                await api(`/api/documents/${doc.id}/reassign-collection${suffix}`, { method: 'POST' });
                                invalidateDocs();
                                toast('Collection updated', 'success');
                              } catch (e: any) {
                                toast(e.message, 'error');
                              }
                            }}
                          >
                            <Folder className="h-3.5 w-3.5" /> Assign collection
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            className="text-danger"
                            onClick={() => {
                              if (window.confirm(`Delete "${doc.filename}" from your library?`)) deleteDoc.mutate(doc.id);
                            }}
                          >
                            <Trash2 className="h-3.5 w-3.5" /> Delete
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <DocumentPreviewDialog
        documentId={previewId}
        open={Boolean(previewId)}
        onOpenChange={(open) => {
          if (!open) setPreviewId(null);
        }}
      />
    </div>
  );
}
