import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { DocumentPreview } from '@/lib/types';
import { formatBytes } from '@/lib/utils';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';

export function DocumentPreviewDialog({
  documentId,
  open,
  onOpenChange,
}: {
  documentId: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [pageOffset, setPageOffset] = useState(0);
  const limit = 20;

  useEffect(() => {
    setPageOffset(0);
  }, [documentId]);

  const { data, isLoading, error } = useQuery({
    queryKey: ['doc-preview', documentId, pageOffset],
    queryFn: () => api<DocumentPreview>(`/api/documents/${documentId}/preview?offset=${pageOffset}&limit=${limit}`),
    enabled: open && Boolean(documentId),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl" title={data?.document.filename || 'Document preview'}>
        {isLoading && <p className="text-sm text-muted-foreground">Loading preview…</p>}
        {error && <p className="text-sm text-danger">{(error as Error).message}</p>}
        {data && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
              <span>Status: {data.document.status}</span>
              <span>Pages: {data.document.page_count}</span>
              <span>Size: {formatBytes(data.document.size_bytes)}</span>
              <span>Total chunks: {data.total_chunks}</span>
            </div>
            {data.document.status !== 'ready' ? (
              <p className="text-sm text-muted-foreground">
                {data.document.error_message || 'This document is still being processed. Preview will be available once ready.'}
              </p>
            ) : (
              <div className="max-h-[55vh] space-y-4 overflow-y-auto pr-2">
                {data.chunks.map((c) => (
                  <div key={c.id} className="space-y-1">
                    <div className="text-xs font-semibold text-accent">
                      Page {c.page_number} · Section {c.chunk_index + 1}
                    </div>
                    <p className="text-sm whitespace-pre-wrap text-foreground">{c.text}</p>
                  </div>
                ))}
              </div>
            )}
            {data.total_chunks > limit && (
              <div className="flex items-center justify-between pt-2">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={pageOffset === 0}
                  onClick={() => setPageOffset(Math.max(0, pageOffset - limit))}
                >
                  Previous
                </Button>
                <span className="text-xs text-muted-foreground">
                  Showing {pageOffset + 1}–{Math.min(pageOffset + limit, data.total_chunks)} of {data.total_chunks}
                </span>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={pageOffset + limit >= data.total_chunks}
                  onClick={() => setPageOffset(pageOffset + limit)}
                >
                  Next
                </Button>
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
