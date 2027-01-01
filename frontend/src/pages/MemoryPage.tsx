import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive, Brain, Check, History, Pencil, Plus, RotateCcw, Sparkles, Trash2 } from 'lucide-react';
import { api } from '@/api/client';
import type { MemoryHistoryItem, MemoryItem } from '@/lib/types';
import { formatDate } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Select } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import { useToast } from '@/components/ui/toast';

const CATEGORIES = [
  { value: 'preference', label: 'Preference' },
  { value: 'project', label: 'Project' },
  { value: 'learning', label: 'Learning' },
  { value: 'note', label: 'Note' },
  { value: 'personal_knowledge', label: 'Personal knowledge' },
  { value: 'personal_note', label: 'Personal note (legacy)' },
  { value: 'project_info', label: 'Project info (legacy)' },
  { value: 'learning_progress', label: 'Learning progress (legacy)' },
  { value: 'frequently_used', label: 'Frequently used (legacy)' },
  { value: 'conversation_summary', label: 'Conversation summary (legacy)' },
];

const labelFor = (cat: string) => CATEGORIES.find((c) => c.value === cat)?.label || cat;

export function MemoryPage() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [category, setCategory] = useState('');
  const [q, setQ] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [newCategory, setNewCategory] = useState('preference');
  const [newContent, setNewContent] = useState('');
  const [editing, setEditing] = useState<MemoryItem | null>(null);
  const [editContent, setEditContent] = useState('');
  const [editCategory, setEditCategory] = useState('preference');
  const [historyMem, setHistoryMem] = useState<MemoryItem | null>(null);

  const { data: memories = [], isLoading } = useQuery({
    queryKey: ['memories', category, q, statusFilter, showArchived],
    queryFn: () => {
      const params = new URLSearchParams();
      if (category) params.set('category', category);
      if (q) params.set('q', q);
      if (statusFilter) params.set('status', statusFilter);
      if (showArchived || statusFilter === 'archived') params.set('include_archived', 'true');
      return api<MemoryItem[]>(`/api/memories?${params.toString()}`);
    },
  });

  const insights = useQuery({ queryKey: ['memory-insights'], queryFn: () => api<any>('/api/memories/insights') });
  const history = useQuery({
    queryKey: ['memory-history', historyMem?.id],
    enabled: Boolean(historyMem),
    queryFn: () => api<MemoryHistoryItem[]>(`/api/memories/${historyMem!.id}/history`),
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['memories'] });
    queryClient.invalidateQueries({ queryKey: ['memory-insights'] });
    queryClient.invalidateQueries({ queryKey: ['memory-history'] });
  };

  const createMem = useMutation({
    mutationFn: () =>
      api('/api/memories', {
        method: 'POST',
        body: JSON.stringify({ category: newCategory, content: newContent.trim(), confidence: 0.95 }),
      }),
    onSuccess: () => {
      setNewContent('');
      invalidate();
      toast('Memory saved', 'success');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const updateMem = useMutation({
    mutationFn: () =>
      api(`/api/memories/${editing?.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ category: editCategory, content: editContent.trim() }),
      }),
    onSuccess: () => {
      setEditing(null);
      invalidate();
      toast('Memory updated', 'success');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const deleteMem = useMutation({
    mutationFn: (id: string) => api(`/api/memories/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      invalidate();
      toast('Memory deleted', 'info');
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const memAction = useMutation({
    mutationFn: ({ id, verb }: { id: string; verb: 'approve' | 'archive' | 'restore' }) =>
      api(`/api/memories/${id}/${verb}`, { method: 'POST' }),
    onSuccess: (_d, vars) => { invalidate(); toast(`Memory ${vars.verb}d`, 'success'); },
    onError: (e: any) => toast(e.message, 'error'),
  });

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold">
          <Brain className="h-5 w-5 text-accent" /> Advanced Memory
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Durable facts, preferences, projects and learning notes across all your chats. Review, archive or restore anything — your control comes first.
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-md border border-border bg-surface p-3">
          <div className="text-xl font-semibold">{insights.data?.counts?.total ?? 0}</div>
          <div className="text-xs text-muted-foreground">Total memories</div>
        </div>
        <div className="rounded-md border border-border bg-surface p-3">
          <div className="text-xl font-semibold">{insights.data?.counts?.by_status?.approved ?? 0}</div>
          <div className="text-xs text-muted-foreground">Approved</div>
        </div>
        <div className="rounded-md border border-border bg-surface p-3">
          <div className="text-xl font-semibold">{insights.data?.conflicts?.length ?? 0}</div>
          <div className="text-xs text-muted-foreground">Potential conflicts</div>
        </div>
      </div>

      <div className="rounded-md border border-border bg-surface p-4 space-y-3">
        <p className="text-sm font-semibold">Add a memory</p>
        <div className="flex flex-col gap-3 sm:flex-row">
          <Select value={newCategory} onChange={(e) => setNewCategory(e.target.value)} className="sm:w-52" aria-label="Memory category">
            {CATEGORIES.filter((c) => c.value !== 'conversation_summary').map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </Select>
          <Textarea
            value={newContent}
            onChange={(e) => setNewContent(e.target.value)}
            placeholder="e.g. I prefer concise bullet-point answers, or मेरा पसंदीदा विषय…"
            rows={2}
            data-testid="memory-content-input"
          />
        </div>
        <div className="flex justify-end">
          <Button size="sm" disabled={newContent.trim().length < 2 || createMem.isPending} onClick={() => createMem.mutate()} data-testid="memory-add-button">
            <Plus className="h-3.5 w-3.5" /> Save memory
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setCategory('')}
          className={`rounded-full px-3 py-1 text-xs font-semibold ${!category ? 'bg-accent text-accent-foreground' : 'bg-muted text-muted-foreground'}`}
        >
          All
        </button>
        {CATEGORIES.slice(0, 5).map((c) => (
          <button
            key={c.value}
            type="button"
            onClick={() => setCategory(c.value === category ? '' : c.value)}
            className={`rounded-full px-3 py-1 text-xs font-semibold ${category === c.value ? 'bg-accent text-accent-foreground' : 'bg-muted text-muted-foreground'}`}
          >
            {c.label}
          </button>
        ))}
        <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="h-8 w-36 text-xs" aria-label="Status filter">
          <option value="">Any status</option>
          <option value="approved">Approved</option>
          <option value="pending">Pending</option>
          <option value="archived">Archived</option>
        </Select>
        <label className="flex items-center gap-1 text-xs text-muted-foreground">
          <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Include archived
        </label>
        <Input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search memories…"
          className="ml-auto h-8 w-48 text-xs"
        />
      </div>

      {insights.data?.conflicts?.length ? (
        <div className="rounded-md border border-border bg-muted/40 p-3 text-sm">
          <div className="flex items-center gap-2 font-medium"><Sparkles size={15} className="text-accent" /> Possible contradictions</div>
          <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
            {insights.data.conflicts.slice(0, 4).map((c: any, i: number) => (
              <li key={i}>“{c.a.content.slice(0, 90)}” ↔ “{c.b.content.slice(0, 90)}”</li>
            ))}
          </ul>
        </div>
      ) : null}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading memories…</p>
      ) : memories.length === 0 ? (
        <div className="rounded-md border border-border py-12 text-center text-sm text-muted-foreground">
          No memories yet. Add one above or tell the assistant things like “Remember that…” or “I prefer…” in chat.
        </div>
      ) : (
        <ul className="space-y-3" data-testid="memory-list">
          {memories.map((m) => (
            <li key={m.id} className="rounded-md border border-border p-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="accent">{labelFor(m.category)}</Badge>
                    <Badge variant={m.status === 'approved' ? 'accent' : 'default'}>{m.status}</Badge>
                    <span className="text-xs text-muted-foreground">
                      Importance {Math.round((m.importance ?? 0.5) * 100)}% · Confidence {Math.round(m.confidence * 100)}%
                    </span>
                  </div>
                  <p className="mt-2 text-sm whitespace-pre-wrap">{m.content}</p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {m.source_type} · Used {m.access_count} times · Updated {formatDate(m.updated_at)}
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  {m.status !== 'approved' && (
                    <Button variant="ghost" size="icon" aria-label="Approve memory" onClick={() => memAction.mutate({ id: m.id, verb: 'approve' })}><Check className="h-4 w-4 text-accent" /></Button>
                  )}
                  {m.status === 'archived' ? (
                    <Button variant="ghost" size="icon" aria-label="Restore memory" onClick={() => memAction.mutate({ id: m.id, verb: 'restore' })}><RotateCcw className="h-4 w-4" /></Button>
                  ) : (
                    <Button variant="ghost" size="icon" aria-label="Archive memory" onClick={() => memAction.mutate({ id: m.id, verb: 'archive' })}><Archive className="h-4 w-4" /></Button>
                  )}
                  <Button variant="ghost" size="icon" aria-label="Memory history" onClick={() => setHistoryMem(m)}><History className="h-4 w-4" /></Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Edit memory"
                    onClick={() => {
                      setEditing(m);
                      setEditContent(m.content);
                      setEditCategory(m.category);
                    }}
                  >
                    <Pencil className="h-4 w-4" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Delete memory"
                    onClick={() => {
                      if (window.confirm('Delete this memory?')) deleteMem.mutate(m.id);
                    }}
                  >
                    <Trash2 className="h-4 w-4 text-danger" />
                  </Button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      <Dialog open={Boolean(editing)} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent title="Edit memory">
          <div className="space-y-4">
            <Select value={editCategory} onChange={(e) => setEditCategory(e.target.value)}>
              {CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </Select>
            <Textarea value={editContent} onChange={(e) => setEditContent(e.target.value)} rows={4} />
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button disabled={editContent.trim().length < 2 || updateMem.isPending} onClick={() => updateMem.mutate()}>
                Save changes
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(historyMem)} onOpenChange={(open) => !open && setHistoryMem(null)}>
        <DialogContent title="Memory history">
          <div className="space-y-3 max-h-[420px] overflow-auto text-sm">
            {(history.data || []).map((h) => (
              <div key={h.id} className="rounded-md border border-border p-3">
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <span className="font-semibold text-foreground">{h.action}</span>
                  <span>{formatDate(h.created_at)}</span>
                </div>
                {h.old_content && <p className="mt-1 text-xs text-muted-foreground line-through">{h.old_content}</p>}
                {h.note && <p className="mt-1 text-xs">{h.note}</p>}
              </div>
            ))}
            {!history.data?.length && <p className="text-sm text-muted-foreground">No history entries.</p>}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
