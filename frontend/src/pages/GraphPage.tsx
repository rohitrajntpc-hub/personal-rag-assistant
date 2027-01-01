import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Network, RefreshCw } from 'lucide-react';
import { api } from '@/api/client';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { useToast } from '@/components/ui/toast';

export function GraphPage() {
  const { toast } = useToast();
  const qc = useQueryClient();
  const [q, setQ] = useState('');
  const graph = useQuery({ queryKey: ['graph', q], queryFn: () => api<any>(`/api/graph${q ? `?q=${encodeURIComponent(q)}` : ''}`) });
  const build = useMutation({
    mutationFn: () => api('/api/graph/build', { method: 'POST', body: JSON.stringify({ include_memories: true }) }),
    onSuccess: (r: any) => { toast(`Graph built: ${r.edges_created} new, ${r.edges_reinforced} reinforced`); qc.invalidateQueries({ queryKey: ['graph'] }); },
    onError: (e: any) => toast(e.message, 'error'),
  });
  const data = graph.data;
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div className="flex items-center justify-between gap-4">
        <div><h1 className="flex items-center gap-2 text-2xl font-semibold"><Network size={22} className="text-accent"/>Knowledge Graph</h1>
        <p className="text-sm text-muted-foreground">Entities and relationships extracted from your documents and memory, with source provenance.</p></div>
        <Button onClick={() => build.mutate()} disabled={build.isPending}><RefreshCw size={15} className="mr-2"/>{build.isPending ? 'Building...' : 'Build / Refresh'}</Button>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <Card><CardContent className="p-4"><div className="text-2xl font-semibold">{data?.stats?.entity_count ?? 0}</div><div className="text-sm text-muted-foreground">Entities</div></CardContent></Card>
        <Card><CardContent className="p-4"><div className="text-2xl font-semibold">{data?.stats?.relationship_count ?? 0}</div><div className="text-sm text-muted-foreground">Relationships</div></CardContent></Card>
        <Card><CardContent className="p-4"><div className="text-2xl font-semibold">{data?.stats?.provenance_count ?? 0}</div><div className="text-sm text-muted-foreground">Source links</div></CardContent></Card>
      </div>
      <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter entities..." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card><CardHeader><CardTitle>Entities</CardTitle></CardHeader><CardContent className="space-y-2 max-h-[480px] overflow-auto">
          {(data?.entities || []).map((e: any) => <div key={e.id} className="rounded-md border border-border p-3"><div className="font-medium">{e.name}</div><div className="text-xs text-muted-foreground">{e.entity_type} · connections {e.degree}</div></div>)}
          {!data?.entities?.length && <p className="text-sm text-muted-foreground">No entities yet. Click Build / Refresh.</p>}
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Relationships</CardTitle></CardHeader><CardContent className="space-y-2 max-h-[480px] overflow-auto">
          {(data?.relationships || []).map((r: any) => <div key={r.id} className="rounded-md border border-border p-3"><div className="text-sm"><span className="font-medium">{r.source_name}</span> <span className="text-accent">{r.relation}</span> <span className="font-medium">{r.target_name}</span></div><div className="mt-1 text-xs text-muted-foreground">Confidence {(r.confidence*100).toFixed(0)}% · {r.sources?.length || 0} source(s){r.sources?.[0]?.page_number ? ` · p.${r.sources[0].page_number}` : ''}</div>{r.sources?.[0]?.snippet && <div className="mt-1 text-xs text-muted-foreground line-clamp-2">“{r.sources[0].snippet}”</div>}</div>)}
          {!data?.relationships?.length && <p className="text-sm text-muted-foreground">No relationships yet.</p>}
        </CardContent></Card>
      </div>
    </div>
  );
}
