import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { SunMedium, CheckCircle2 } from 'lucide-react';
import { api } from '@/api/client';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { useToast } from '@/components/ui/toast';

export function BriefingPage() {
  const { toast } = useToast();
  const qc = useQueryClient();
  const briefings = useQuery({ queryKey: ['briefings'], queryFn: () => api<any[]>('/api/productivity/briefings') });
  const actions = useQuery({ queryKey: ['actions'], queryFn: () => api<any[]>('/api/productivity/actions?status=open') });
  const generate = useMutation({
    mutationFn: (period: string) => api<any>(`/api/productivity/briefings/generate?period=${period}`, { method: 'POST' }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['briefings'] }); qc.invalidateQueries({ queryKey: ['actions'] }); toast('Briefing generated'); },
    onError: (e: any) => toast(e.message, 'error'),
  });
  const complete = useMutation({
    mutationFn: (id: string) => api(`/api/productivity/actions/${id}`, { method: 'PATCH', body: JSON.stringify({ status: 'done' }) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['actions'] }); },
  });
  const latest = briefings.data?.[0];
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div className="flex items-center justify-between gap-4"><div><h1 className="flex items-center gap-2 text-2xl font-semibold"><SunMedium size={22} className="text-accent"/>Daily Briefing</h1>
      <p className="text-sm text-muted-foreground">Recent activity, open actions, pending items, and suggested next steps.</p></div>
      <div className="flex gap-2"><Button variant="secondary" onClick={()=>generate.mutate('daily')} disabled={generate.isPending}>Generate daily</Button><Button variant="secondary" onClick={()=>generate.mutate('weekly')} disabled={generate.isPending}>Generate weekly</Button></div></div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card><CardHeader><CardTitle>Open action items</CardTitle></CardHeader><CardContent className="space-y-2">
          {(actions.data||[]).map((a:any)=><div key={a.id} className="flex items-start justify-between gap-3 rounded-md border border-border p-3"><div><div className="text-sm">{a.text}</div><div className="text-xs text-muted-foreground">{a.source_type}{a.due_hint?` · due ${a.due_hint}`:''}</div></div><Button size="sm" variant="ghost" onClick={()=>complete.mutate(a.id)}><CheckCircle2 size={16}/></Button></div>)}
          {!actions.data?.length && <p className="text-sm text-muted-foreground">No open actions.</p>}
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Latest briefing</CardTitle></CardHeader><CardContent>
          {latest ? <pre className="whitespace-pre-wrap text-sm text-foreground">{latest.markdown}</pre> : <p className="text-sm text-muted-foreground">No briefing generated yet.</p>}
        </CardContent></Card>
      </div>
    </div>
  );
}
