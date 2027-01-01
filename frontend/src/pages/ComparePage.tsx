import React, { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeftRight, Download, Trash2 } from 'lucide-react';
import { api, downloadProtectedFile } from '@/api/client';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { useToast } from '@/components/ui/toast';
import type { DocumentItem } from '@/lib/types';

export function ComparePage() {
  const { toast } = useToast();
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string[]>([]);
  const [active, setActive] = useState<any>(null);

  const docs = useQuery({
    queryKey: ['documents', 'compare'],
    queryFn: () => api<{ items: DocumentItem[] }>('/api/documents?page_size=100'),
  });
  const ready = (docs.data?.items || []).filter((d) => d.status === 'ready');
  const comparisons = useQuery({ queryKey: ['comparisons'], queryFn: () => api<any[]>('/api/comparisons') });

  useEffect(() => {
    setSelected((prev) => prev.filter((id) => ready.some((d) => d.id === id)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docs.data]);

  const toggle = (id: string) =>
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : prev.length < 5 ? [...prev, id] : prev,
    );

  const create = useMutation({
    mutationFn: () => api<any>('/api/comparisons', { method: 'POST', body: JSON.stringify({ document_ids: selected }) }),
    onSuccess: (r) => { setActive(r); qc.invalidateQueries({ queryKey: ['comparisons'] }); toast('Comparison created'); },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/comparisons/${id}`, { method: 'DELETE' }),
    onSuccess: (_d, id) => {
      if (active?.id === id) setActive(null);
      qc.invalidateQueries({ queryKey: ['comparisons'] });
      toast('Comparison deleted');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold"><ArrowLeftRight size={22} className="text-accent" />Document Intelligence</h1>
        <p className="text-sm text-muted-foreground">Compare 2–5 documents for similarities, differences, contradictions, and cited facts.</p>
      </div>

      <Card><CardHeader><CardTitle>Select documents ({selected.length}/5)</CardTitle></CardHeader><CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          {ready.map((d) => (
            <button
              key={d.id}
              type="button"
              onClick={() => toggle(d.id)}
              className={`rounded-md border px-3 py-1.5 text-sm ${selected.includes(d.id) ? 'border-accent bg-accent-soft text-accent font-semibold' : 'border-border hover:bg-muted'}`}
            >
              {d.filename}
            </button>
          ))}
          {!ready.length && <p className="text-sm text-muted-foreground">No ready documents. Upload files in the Library first.</p>}
        </div>
        <Button onClick={() => create.mutate()} disabled={create.isPending || selected.length < 2}>
          {create.isPending ? 'Comparing...' : 'Compare selected'}
        </Button>
      </CardContent></Card>

      {active && (
        <Card><CardHeader className="flex flex-row items-center justify-between"><CardTitle>{active.title}</CardTitle>
          <div className="flex gap-2">
            <Button size="sm" variant="secondary" aria-label="Export comparison" onClick={() => downloadProtectedFile(`/api/comparisons/${active.id}/export`, 'comparison.md').catch((e) => toast(e.message, 'error'))}><Download size={15} /></Button>
            <Button size="sm" variant="ghost" onClick={() => remove.mutate(active.id)}><Trash2 size={15} /></Button>
          </div>
        </CardHeader><CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-3">
            <div><div className="text-sm font-medium">Similarities</div><div className="text-xs text-muted-foreground">{active.similarities?.length || 0}</div></div>
            <div><div className="text-sm font-medium">Differences</div><div className="text-xs text-muted-foreground">{active.differences?.length || 0}</div></div>
            <div><div className="text-sm font-medium">Contradictions</div><div className="text-xs text-muted-foreground">{active.contradictions?.length || 0}</div></div>
          </div>
          <pre className="max-h-[520px] overflow-auto whitespace-pre-wrap rounded-md bg-muted p-4 text-sm">{active.markdown}</pre>
        </CardContent></Card>
      )}

      <Card><CardHeader><CardTitle>Saved comparisons</CardTitle></CardHeader><CardContent className="space-y-2">
        {(comparisons.data || []).map((c: any) => (
          <button key={c.id} className="w-full rounded-md border border-border p-3 text-left hover:bg-muted" onClick={async () => setActive(await api(`/api/comparisons/${c.id}`))}>
            <div className="font-medium">{c.title}</div>
            <div className="text-xs text-muted-foreground">{new Date(c.created_at).toLocaleString()} · {c.similarity_count} similarities · {c.contradiction_count} contradictions</div>
          </button>
        ))}
        {!comparisons.data?.length && <p className="text-sm text-muted-foreground">No saved comparisons yet.</p>}
      </CardContent></Card>
    </div>
  );
}
