import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { GraduationCap } from 'lucide-react';
import { api } from '@/api/client';
import { useUIStore } from '@/stores/uiStore';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { useToast } from '@/components/ui/toast';

export function StudyPage() {
  const { toast } = useToast();
  const { locale } = useUIStore();
  const qc = useQueryClient();
  const [topic, setTopic] = useState('');
  const [kind, setKind] = useState('flashcards');
  const [active, setActive] = useState<any>(null);
  const decks = useQuery({ queryKey: ['study-decks'], queryFn: () => api<any[]>('/api/study/decks') });
  const gen = useMutation({
    mutationFn: () => api<any>('/api/study/generate', { method: 'POST', body: JSON.stringify({ topic, kind, count: 6, difficulty: 'medium', language: locale === 'hi' ? 'hi' : 'en' }) }),
    onSuccess: (d) => { setActive(d); qc.invalidateQueries({ queryKey: ['study-decks'] }); toast('Study material generated'); },
    onError: (e: any) => toast(e.message, 'error'),
  });
  const review = useMutation({
    mutationFn: ({ deckId, item_id, score }: any) => api(`/api/study/decks/${deckId}/review`, { method: 'POST', body: JSON.stringify({ item_id, score }) }),
    onSuccess: () => toast('Progress saved'),
    onError: (e: any) => toast(e.message, 'error'),
  });
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div><h1 className="flex items-center gap-2 text-2xl font-semibold"><GraduationCap size={22} className="text-accent"/>Study Mode</h1>
      <p className="text-sm text-muted-foreground">Generate flashcards, quizzes, and summaries from your documents with source-backed answers.</p></div>
      <Card><CardContent className="flex flex-wrap gap-3 p-4 items-end">
        <div className="flex-1 min-w-[220px]"><label className="text-sm font-medium">Topic</label><Input value={topic} onChange={(e)=>setTopic(e.target.value)} placeholder="e.g. VPN policy" /></div>
        <div><label className="text-sm font-medium">Type</label><select className="mt-1 h-10 rounded-md border border-border bg-surface px-3 text-sm" value={kind} onChange={(e)=>setKind(e.target.value)}><option value="flashcards">Flashcards</option><option value="quiz">Quiz</option><option value="exam">Exam questions</option><option value="summary">Summary</option></select></div>
        <Button onClick={()=>gen.mutate()} disabled={gen.isPending || topic.trim().length<2}>{gen.isPending?'Generating...':'Generate'}</Button>
      </CardContent></Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card><CardHeader><CardTitle>Decks</CardTitle></CardHeader><CardContent className="space-y-2">
          {(decks.data||[]).map((d:any)=><button key={d.id} className="w-full rounded-md border border-border p-3 text-left hover:bg-muted" onClick={async()=>setActive(await api(`/api/study/decks/${d.id}`))}><div className="font-medium">{d.title}</div><div className="text-xs text-muted-foreground">{d.kind} · {d.item_count} items</div></button>)}
          {!decks.data?.length && <p className="text-sm text-muted-foreground">No study decks yet.</p>}
        </CardContent></Card>
        <Card><CardHeader><CardTitle>{active?.title || 'Preview'}</CardTitle></CardHeader><CardContent className="space-y-3 max-h-[560px] overflow-auto">
          {(active?.items||[]).map((it:any)=>(<div key={it.id} className="rounded-md border border-border p-3 space-y-2">
            <div className="text-sm font-medium">{it.front || it.question || it.heading}</div>
            {it.options && <ul className="list-disc pl-5 text-sm text-muted-foreground">{it.options.map((o:string,i:number)=><li key={i}>{o}</li>)}</ul>}
            <details className="text-sm"><summary className="cursor-pointer text-accent">Show answer</summary><div className="mt-2 text-muted-foreground whitespace-pre-wrap">{it.back || it.answer || it.summary}</div>
            <div className="mt-1 text-xs text-muted-foreground">Source: {it.source?.filename} p.{it.source?.page_number}</div>
            {active?.id && <div className="mt-2 flex gap-2"><Button size="sm" variant="secondary" onClick={()=>review.mutate({deckId:active.id,item_id:it.id,score:1})}>I knew it</Button><Button size="sm" variant="secondary" onClick={()=>review.mutate({deckId:active.id,item_id:it.id,score:0.4})}>Needs review</Button></div>}
            </details>
          </div>))}
          {!active?.items?.length && <p className="text-sm text-muted-foreground">Generate or open a deck.</p>}
        </CardContent></Card>
      </div>
    </div>
  );
}
