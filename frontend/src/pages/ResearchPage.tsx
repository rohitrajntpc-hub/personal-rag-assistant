import React, { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { FlaskConical } from 'lucide-react';
import { api } from '@/api/client';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Textarea } from '@/components/ui/textarea';
import { useToast } from '@/components/ui/toast';

export function ResearchPage() {
  const { toast } = useToast();
  const [question, setQuestion] = useState('');
  const [result, setResult] = useState<any>(null);
  const reports = useQuery({ queryKey: ['research-reports'], queryFn: () => api<any[]>('/api/research/reports') });
  const run = useMutation({
    mutationFn: () => api<any>('/api/research/run', { method: 'POST', body: JSON.stringify({ question }) }),
    onSuccess: (r) => { setResult(r); toast('Research completed'); },
    onError: (e: any) => toast(e.message, 'error'),
  });
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div><h1 className="flex items-center gap-2 text-2xl font-semibold"><FlaskConical size={22} className="text-accent"/>Autonomous Research Agent</h1>
      <p className="text-sm text-muted-foreground">Plans retrieval, gathers evidence across your documents, verifies claims, and stores a grounded report.</p></div>
      <Card><CardHeader><CardTitle>New research task</CardTitle></CardHeader><CardContent className="space-y-3">
        <Textarea value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask a research question across your documents..." rows={4} />
        <Button onClick={() => run.mutate()} disabled={run.isPending || question.trim().length < 3}>{run.isPending ? 'Researching...' : 'Run research'}</Button>
      </CardContent></Card>
      {result && <Card><CardHeader><CardTitle>Report</CardTitle></CardHeader><CardContent className="space-y-3">
        <div className="text-xs text-muted-foreground">Status: {result.status} · Sources: {result.report?.sources?.length || 0}</div>
        <pre className="whitespace-pre-wrap rounded-md bg-muted p-4 text-sm">{result.report?.markdown}</pre>
        {result.report?.gaps?.length > 0 && <div><div className="text-sm font-medium">Gaps</div><ul className="list-disc pl-5 text-sm text-muted-foreground">{result.report.gaps.map((g: string, i: number) => <li key={i}>{g}</li>)}</ul></div>}
      </CardContent></Card>}
      <Card><CardHeader><CardTitle>Saved reports</CardTitle></CardHeader><CardContent className="space-y-2">
        {(reports.data || []).map((r: any) => <button key={r.id} className="w-full rounded-md border border-border p-3 text-left hover:bg-muted" onClick={async()=>{ const d=await api(`/api/research/reports/${r.id}`); setResult({status:'completed', report:d}); }}><div className="font-medium">{r.question}</div><div className="text-xs text-muted-foreground">{new Date(r.created_at).toLocaleString()} · {r.source_count} sources</div></button>)}
        {!reports.data?.length && <p className="text-sm text-muted-foreground">No reports yet.</p>}
      </CardContent></Card>
    </div>
  );
}
