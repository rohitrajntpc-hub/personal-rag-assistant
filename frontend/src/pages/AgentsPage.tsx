import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bot, Play, CheckCircle2, XCircle, ShieldAlert, Wrench } from 'lucide-react';
import { api } from '@/api/client';
import type {
  AgentExecution,
  AgentInfo,
  ConversationItem,
  DocumentListResponse,
} from '@/lib/types';
import { formatDate } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Select } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { MarkdownContent } from '@/components/chat/MarkdownContent';
import { useToast } from '@/components/ui/toast';

const STATUS_VARIANT: Record<string, 'accent' | 'default' | 'danger'> = {
  completed: 'accent',
  running: 'default',
  awaiting_approval: 'default',
  failed: 'danger',
  cancelled: 'default',
};

export function AgentsPage() {
  const queryClient = useQueryClient();
  const { toast } = useToast();

  const [agentName, setAgentName] = useState('document_research');
  const [task, setTask] = useState('');
  const [convId, setConvId] = useState('');
  const [selectedDocs, setSelectedDocs] = useState<string[]>([]);
  const [current, setCurrent] = useState<AgentExecution | null>(null);

  const { data: agents = [] } = useQuery({
    queryKey: ['agents'],
    queryFn: () => api<AgentInfo[]>('/api/agents'),
  });
  const { data: executions = [] } = useQuery({
    queryKey: ['agent-executions'],
    queryFn: () => api<AgentExecution[]>('/api/agents/executions?page=1&page_size=20'),
  });
  const { data: docsData } = useQuery({
    queryKey: ['documents', 'agent-picker'],
    queryFn: () => api<DocumentListResponse>('/api/documents?page=1&page_size=100'),
  });
  const { data: conversations = [] } = useQuery({
    queryKey: ['conversations'],
    queryFn: () => api<ConversationItem[]>('/api/conversations'),
  });

  const invalidateHistory = () => queryClient.invalidateQueries({ queryKey: ['agent-executions'] });

  const runAgent = useMutation({
    mutationFn: () => {
      const isSummary = agentName === 'conversation_summary';
      return api<AgentExecution>('/api/agents/run', {
        method: 'POST',
        body: JSON.stringify({
          agent_name: agentName,
          task: isSummary ? convId : task,
          document_ids: selectedDocs,
          extra: isSummary ? { conversation_id: convId } : {},
        }),
      });
    },
    onSuccess: (exec) => {
      setCurrent(exec);
      invalidateHistory();
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const approveAgent = useMutation({
    mutationFn: ({ id, approved }: { id: string; approved: boolean }) =>
      api<AgentExecution>(`/api/agents/${id}/approve`, {
        method: 'POST',
        body: JSON.stringify({ approved }),
      }),
    onSuccess: (exec) => {
      setCurrent(exec);
      invalidateHistory();
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const selectedInfo = agents.find((a) => a.name === agentName);
  const isSummary = agentName === 'conversation_summary';
  const canRun = isSummary ? Boolean(convId) : task.trim().length >= 2;

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold">
          <Bot className="h-5 w-5 text-accent" /> Agents
        </h1>
        <p className="text-sm text-muted-foreground">
          Controlled LangGraph workflows with bounded loops, full tool logs, and human approval for external actions.
        </p>
      </div>

      {/* Agent cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {agents.map((a) => (
          <button
            key={a.name}
            type="button"
            onClick={() => setAgentName(a.name)}
            className={`rounded-md border p-4 text-left transition-colors duration-fast ${
              agentName === a.name ? 'border-accent bg-accent-soft' : 'border-border bg-background hover:bg-surface'
            }`}
          >
            <div className="flex items-center justify-between">
              <p className="text-sm font-semibold">{a.label}</p>
              {a.requires_approval && <ShieldAlert className="h-4 w-4 text-accent" />}
            </div>
            <p className="mt-1.5 text-xs text-muted-foreground">{a.description}</p>
          </button>
        ))}
      </div>

      {/* Run form */}
      <div className="rounded-md border border-border p-4 space-y-4">
        <h2 className="text-sm font-semibold">Run: {selectedInfo?.label || agentName}</h2>
        {isSummary ? (
          <div className="space-y-1.5">
            <label className="text-xs text-muted-foreground">Conversation to summarize</label>
            <Select value={convId} onChange={(e) => setConvId(e.target.value)} data-testid="agent-conversation-select">
              <option value="">Select a conversation…</option>
              {conversations.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}
                </option>
              ))}
            </Select>
          </div>
        ) : (
          <Textarea
            value={task}
            onChange={(e) => setTask(e.target.value)}
            placeholder="Describe the task, question or goal for the agent…"
            rows={3}
            data-testid="agent-task-input"
          />
        )}

        {!isSummary && (
          <details className="text-xs">
            <summary className="cursor-pointer text-muted-foreground">Limit to specific documents ({selectedDocs.length} selected)</summary>
            <div className="mt-2 grid max-h-40 grid-cols-1 gap-1 overflow-y-auto rounded-md bg-surface p-2 sm:grid-cols-2">
              {(docsData?.items || []).map((d) => (
                <label key={d.id} className="flex items-center gap-2 truncate">
                  <input
                    type="checkbox"
                    checked={selectedDocs.includes(d.id)}
                    onChange={() =>
                      setSelectedDocs((prev) =>
                        prev.includes(d.id) ? prev.filter((x) => x !== d.id) : [...prev, d.id],
                      )
                    }
                    className="accent-teal-700"
                  />
                  <span className="truncate">{d.filename}</span>
                </label>
              ))}
            </div>
          </details>
        )}

        <div className="flex items-center justify-between">
          <span className="text-xs text-muted-foreground">Loop limit enforced by server · every tool call is logged</span>
          <Button onClick={() => runAgent.mutate()} disabled={!canRun || runAgent.isPending} data-testid="agent-run-button">
            <Play className="h-3.5 w-3.5" /> {runAgent.isPending ? 'Running…' : 'Run agent'}
          </Button>
        </div>
      </div>

      {/* Current execution */}
      {current && (
        <div className="rounded-md border border-border p-5 space-y-4" data-testid="agent-result">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold">{current.agent_name}</span>
              <Badge variant={STATUS_VARIANT[current.status] || 'default'} data-testid="agent-status">
                {current.status}
              </Badge>
            </div>
            <span className="text-xs text-muted-foreground">{formatDate(current.created_at)}</span>
          </div>

          {current.status === 'awaiting_approval' && (
            <div className="rounded-md border border-accent bg-accent-soft p-4 space-y-3">
              <p className="flex items-center gap-2 text-sm font-semibold text-accent">
                <ShieldAlert className="h-4 w-4" /> Human approval required
              </p>
              <p className="text-xs text-foreground">
                {current.output_data?.pending_action?.reason || 'This agent wants to perform an external action.'}
              </p>
              <pre className="overflow-x-auto rounded bg-background p-2 text-xs">
                {JSON.stringify(current.output_data?.pending_action || {}, null, 2)}
              </pre>
              <div className="flex gap-2">
                <Button size="sm" onClick={() => approveAgent.mutate({ id: current.id, approved: true })} disabled={approveAgent.isPending}>
                  <CheckCircle2 className="h-3.5 w-3.5" /> Approve
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => approveAgent.mutate({ id: current.id, approved: false })}
                  disabled={approveAgent.isPending}
                >
                  <XCircle className="h-3.5 w-3.5" /> Reject
                </Button>
              </div>
            </div>
          )}

          {current.error_message && (
            <div className="rounded-md bg-red-500/10 p-3 text-sm text-danger">{current.error_message}</div>
          )}

          {current.output_data?.answer && (
            <div className="space-y-3">
              <MarkdownContent
                content={current.output_data.answer}
                citations={Array.isArray(current.output_data.citations) ? current.output_data.citations : []}
              />
              {Array.isArray(current.output_data.citations) && current.output_data.citations.length > 0 && (
                <div className="space-y-1.5 border-t border-border pt-3">
                  <p className="text-xs font-semibold text-muted-foreground">Sources used</p>
                  {current.output_data.citations.map((c: any) => (
                    <div key={`${c.index}-${c.chunk_id}`} className="text-xs text-muted-foreground">
                      <span className="font-semibold text-accent">[{c.index}]</span>{' '}
                      {c.url ? (
                        <a href={c.url} target="_blank" rel="noreferrer" className="underline hover:text-accent">{c.filename}</a>
                      ) : (
                        c.filename
                      )}
                      {typeof c.page_number === 'number' && c.page_number > 0 && !String(c.filename).startsWith('message-') && ` · p. ${c.page_number}`}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {current.tool_logs && current.tool_logs.length > 0 && (
            <div className="space-y-2">
              <p className="flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
                <Wrench className="h-3.5 w-3.5" /> Tool logs ({current.tool_logs.length})
              </p>
              <div className="overflow-x-auto rounded-md border border-border">
                <table className="w-full text-left text-xs">
                  <thead className="bg-surface text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2">Tool</th>
                      <th className="px-3 py-2">Status</th>
                      <th className="px-3 py-2">Summary</th>
                      <th className="px-3 py-2">Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {current.tool_logs.map((l, i) => (
                      <tr key={i} className="border-t border-border">
                        <td className="px-3 py-2 font-mono">{l.tool}</td>
                        <td className="px-3 py-2">{l.status}</td>
                        <td className="px-3 py-2 max-w-md truncate" title={l.result_summary}>
                          {l.result_summary}
                        </td>
                        <td className="px-3 py-2">{l.duration_ms != null ? `${Math.round(l.duration_ms)} ms` : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* History */}
      <div className="space-y-2">
        <h2 className="text-sm font-semibold">Recent runs</h2>
        {executions.length === 0 ? (
          <p className="text-xs text-muted-foreground">No agent runs yet.</p>
        ) : (
          <div className="divide-y divide-border rounded-md border border-border">
            {executions.map((ex) => (
              <button
                key={ex.id}
                type="button"
                onClick={async () => {
                  try {
                    const detail = await api<AgentExecution>(`/api/agents/executions/${ex.id}`);
                    setCurrent(detail);
                  } catch (e: any) {
                    toast(e.message, 'error');
                  }
                }}
                className="flex w-full items-center justify-between px-4 py-3 text-left hover:bg-surface"
              >
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold">{ex.input_data?.task || ex.agent_name}</p>
                  <p className="text-xs text-muted-foreground">
                    {ex.agent_name} · {formatDate(ex.created_at)}
                  </p>
                </div>
                <Badge variant={STATUS_VARIANT[ex.status] || 'default'}>{ex.status}</Badge>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
