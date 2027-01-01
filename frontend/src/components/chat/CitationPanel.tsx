import { useState } from 'react';
import { X, FileText, Eye, ExternalLink } from 'lucide-react';
import type { Citation } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { DocumentPreviewDialog } from '@/components/documents/DocumentPreviewDialog';

export function CitationPanel({
  citations,
  activeIndex,
  onSelect,
  onClose,
}: {
  citations: Citation[];
  activeIndex: number | null;
  onSelect: (index: number) => void;
  onClose: () => void;
}) {
  const [previewDocId, setPreviewDocId] = useState<string | null>(null);
  const ordered = [...citations].sort((a, b) => a.index - b.index);

  return (
    <aside className="w-full lg:w-80 shrink-0 border-t lg:border-t-0 lg:border-l border-border bg-background flex flex-col max-h-full">
      <div className="flex h-12 items-center justify-between px-4">
        <h2 className="text-sm font-semibold">Sources ({citations.length})</h2>
        <button type="button" onClick={onClose} aria-label="Close sources" className="rounded p-1 text-muted-foreground hover:bg-muted">
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="flex-1 overflow-y-auto space-y-4 px-4 pb-6">
        {ordered.length === 0 && <p className="text-sm text-muted-foreground">No sources attached.</p>}
        {ordered.map((c) => {
          const active = c.index === activeIndex;
          return (
            <div
              key={`${c.chunk_id}-${c.index}`}
              onClick={() => onSelect(c.index)}
              className={`cursor-pointer rounded-md p-3 transition-colors duration-fast ${
                active ? 'bg-accent-soft' : 'bg-surface hover:bg-muted'
              }`}
            >
              <div className="flex items-start gap-2">
                <span className="mt-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-sm bg-accent text-[11px] font-semibold text-accent-foreground">
                  {c.index}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold flex items-center gap-1.5">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                    {c.filename}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {c.page_number > 0 ? `Page ${c.page_number}` : c.url ? 'External source' : 'Conversation context'}
                  </p>
                </div>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-foreground/90">{c.snippet}</p>
              <div className="mt-2 flex items-center justify-between gap-2">
                {c.url ? (
                  <a
                    href={c.url}
                    target="_blank"
                    rel="noreferrer"
                    onClick={(e) => e.stopPropagation()}
                    className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
                  >
                    <ExternalLink className="h-3 w-3" /> Open source
                  </a>
                ) : /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(c.document_id || '') ? (
                  <Button
                    variant="link"
                    size="sm"
                    className="h-auto p-0 text-xs"
                    onClick={(e) => {
                      e.stopPropagation();
                      setPreviewDocId(c.document_id);
                    }}
                  >
                    <Eye className="h-3 w-3" /> Open document
                  </Button>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
      <DocumentPreviewDialog
        documentId={previewDocId}
        open={Boolean(previewDocId)}
        onOpenChange={(open) => {
          if (!open) setPreviewDocId(null);
        }}
      />
    </aside>
  );
}
