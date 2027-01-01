import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import {
  Send,
  Square,
  Paperclip,
  BookOpen,
  ChevronDown,
  Copy,
  Check,
  RotateCcw,
  X,
  FileText,
  Check as CheckIcon,
  Mic,
  MicOff,
  Volume2,
  VolumeX,
  Download,
} from 'lucide-react';
import { api, streamChat, uploadDocument, type ChatStreamStage } from '@/api/client';
import type {
  Citation,
  ConversationDetail,
  DocumentItem,
  DocumentListResponse,
  MessageItem,
} from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Badge } from '@/components/ui/badge';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { MarkdownContent } from '@/components/chat/MarkdownContent';
import { CitationPanel } from '@/components/chat/CitationPanel';
import { t, useUIStore } from '@/stores/uiStore';
import { useVoiceStore } from '@/stores/voiceStore';
import {
  isSpeechRecognitionSupported,
  isSpeechSynthesisSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
  voiceLangFromLocale,
  type RecognitionHandle,
} from '@/lib/voice';
import { useToast } from '@/components/ui/toast';

export function ChatPage() {
  const { id } = useParams<{ id: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { locale } = useUIStore();
  const { voiceLang, autoSpeak, speechRate } = useVoiceStore();
  const { toast } = useToast();
  const reduceMotion = useReducedMotion();

  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [streamStage, setStreamStage] = useState<'searching' | ChatStreamStage>('searching');
  const [streamText, setStreamText] = useState('');
  const [streamCitations, setStreamCitations] = useState<Citation[]>([]);
  const [streamVerification, setStreamVerification] = useState<any>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const lastErrorRef = useRef<string | null>(null);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [provider, setProvider] = useState<string>('auto');
  const [pickerOpen, setPickerOpen] = useState(false);
  const [followUps, setFollowUps] = useState<string[]>([]);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [activeCitations, setActiveCitations] = useState<Citation[]>([]);
  const [activeCitationIndex, setActiveCitationIndex] = useState<number | null>(null);
  const [citationsPanelOpen, setCitationsPanelOpen] = useState(false);
  const [uploadingDoc, setUploadingDoc] = useState<{ name: string; pct: number } | null>(null);
  const [attachedFiles, setAttachedFiles] = useState<DocumentItem[]>([]);
  const [listening, setListening] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const initialPromptHandled = useRef(false);
  const messagesConvIdRef = useRef<string | null>(null);
  const recognitionRef = useRef<RecognitionHandle | null>(null);
  const autoSpeakRef = useRef(autoSpeak);
  const speechPrefsRef = useRef({ locale, voiceLang, speechRate });
  const sendPromptRef = useRef<(text: string) => void>(() => {});

  useEffect(() => {
    autoSpeakRef.current = autoSpeak;
    speechPrefsRef.current = { locale, voiceLang, speechRate };
  }, [autoSpeak, locale, voiceLang, speechRate]);

  useEffect(() => () => {
    recognitionRef.current?.stop();
    stopSpeaking();
  }, []);

  const { data: conversation } = useQuery({
    queryKey: ['conversation', id],
    queryFn: () => api<ConversationDetail>(`/api/conversations/${id}`),
    enabled: Boolean(id),
  });

  const { data: docsData } = useQuery({
    queryKey: ['documents', 'all-ready'],
    queryFn: () => api<DocumentListResponse>('/api/documents?page=1&page_size=100'),
  });
  const allDocs = docsData?.items || [];

  useEffect(() => {
    if (!id) {
      if (messagesConvIdRef.current !== null) {
        messagesConvIdRef.current = null;
        setMessages([]);
        setSelectedDocIds([]);
        setFollowUps([]);
      }
      return;
    }
    if (conversation && messagesConvIdRef.current !== id) {
      messagesConvIdRef.current = id;
      setMessages(conversation.messages || []);
      setSelectedDocIds(conversation.selected_document_ids || []);
      setFollowUps([]);
      setErrorBanner(null);
    }
  }, [id, conversation]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth' });
  }, [messages.length, streamText, reduceMotion]);

  const runStream = useCallback(
    async (
      prompt: string,
      convId: string | null,
      endpoint: '/api/chat/stream' | '/api/chat/regenerate' = '/api/chat/stream',
    ) => {
      setStreaming(true);
      setStreamStage('searching');
      setStreamText('');
      setStreamCitations([]);
      setStreamVerification(null);
      setErrorBanner(null);
      setFollowUps([]);
      const controller = new AbortController();
      abortRef.current = controller;
      let accText = '';
      let accCitations: Citation[] = [];
      let resolvedConvId = convId;

      try {
        await streamChat(
          {
            message: prompt,
            conversation_id: convId || undefined,
            document_ids: selectedDocIds,
            provider: provider === 'auto' ? undefined : provider,
          },
          {
            onMeta: (meta) => {
              resolvedConvId = meta.conversation_id;
              if (!convId && meta.conversation_id) {
                navigate(`/chat/${meta.conversation_id}`, { replace: true });
                messagesConvIdRef.current = meta.conversation_id;
              }
            },
            onCitations: (cites) => {
              accCitations = cites;
              setStreamCitations(cites);
            },
            onProgress: setStreamStage,
            onToken: (delta) => {
              accText += delta;
              setStreamText(accText);
            },
            onVerification: (data) => {
              setStreamVerification(data);
            },
            onDone: (doneData) => {
              const assistantMsg: MessageItem = {
                id: doneData.message_id,
                role: 'assistant',
                content: accText,
                citations: accCitations,
                model: doneData.model,
                used_fallback: doneData.used_fallback,
                created_at: new Date().toISOString(),
              };
              setMessages((prev) => {
                // Avoid duplicating if already replaced
                if (prev.some((m) => m.id === assistantMsg.id)) return prev;
                return [...prev, assistantMsg];
              });
              if (doneData.used_fallback || doneData.model === 'retrieval-only') {
                const fallbackMsg = doneData.fallback_reason
                  ? `Safe extractive fallback dikhaya gaya. Reason: ${doneData.fallback_reason}`
                  : lastErrorRef.current
                    ? `Safe extractive fallback dikhaya gaya. Reason: ${lastErrorRef.current}`
                    : 'Safe extractive fallback dikhaya gaya (LLM unavailable/rate-limited).';
                setErrorBanner(fallbackMsg);
                lastErrorRef.current = fallbackMsg;
              }
              setStreamText('');
              setStreamCitations([]);
              setStreamVerification(null);
              setFollowUps(doneData.follow_ups || []);
              if (autoSpeakRef.current && accText.trim()) {
                const prefs = speechPrefsRef.current;
                speakText(accText, {
                  lang: voiceLangFromLocale(prefs.locale, prefs.voiceLang),
                  rate: prefs.speechRate,
                  onStart: () => setSpeakingMsgId(doneData.message_id),
                  onEnd: () => setSpeakingMsgId(null),
                  onError: () => setSpeakingMsgId(null),
                });
              }
            },
            onError: (msg) => {
              const reason = msg || 'Streaming error';
              setErrorBanner(reason);
              lastErrorRef.current = reason;
              if (accText.trim()) {
                setMessages((prev) => [
                  ...prev,
                  {
                    id: `partial-${Date.now()}`,
                    role: 'assistant',
                    content: accText + '\n\n*(Generation interrupted)*',
                    citations: accCitations,
                    created_at: new Date().toISOString(),
                  },
                ]);
              }
            },
          },
          controller.signal,
          endpoint,
        );
      } catch (err: any) {
        if (err?.name !== 'AbortError') {
          const msg = err?.message || 'Failed to generate response';
          setErrorBanner(msg);
          lastErrorRef.current = msg;
        } else if (accText.trim()) {
          // Keep partial answer when stopped by user
          setMessages((prev) => [
            ...prev,
            {
              id: `partial-${Date.now()}`,
              role: 'assistant',
              content: accText + '\n\n*(Generation stopped)*',
              citations: accCitations,
              created_at: new Date().toISOString(),
            },
          ]);
        }
      } finally {
        setStreaming(false);
        setStreamText('');
        setStreamCitations([]);
        setStreamVerification(null);
        abortRef.current = null;
        queryClient.invalidateQueries({ queryKey: ['conversations'] });
        if (resolvedConvId) queryClient.invalidateQueries({ queryKey: ['conversation', resolvedConvId] });
      }
    },
    [navigate, provider, queryClient, selectedDocIds],
  );

  useEffect(() => {
    const initial = (location.state as { initialPrompt?: string } | null)?.initialPrompt;
    if (initial && !id && !initialPromptHandled.current) {
      initialPromptHandled.current = true;
      window.history.replaceState({}, '');
      setMessages([
        { id: `local-${Date.now()}`, role: 'user', content: initial, citations: [], created_at: new Date().toISOString() },
      ]);
      runStream(initial, null);
    }
  }, [location.state, id, runStream]);

  const sendPrompt = (text: string) => {
    const prompt = text.trim();
    if (!prompt || streaming) return;
    setInput('');
    setErrorBanner(null);
    lastErrorRef.current = null;
    setMessages((prev) => [
      ...prev,
      { id: `local-${Date.now()}`, role: 'user', content: prompt, citations: [], created_at: new Date().toISOString() },
    ]);
    runStream(prompt, id || null);
  };
  sendPromptRef.current = sendPrompt;

  const handleSend = () => sendPrompt(input);

  const handleStop = () => {
    abortRef.current?.abort();
    stopSpeaking();
    setSpeakingMsgId(null);
    setStreaming(false);
  };

  const handleToggleMic = () => {
    if (listening) {
      recognitionRef.current?.stop();
      recognitionRef.current = null;
      setListening(false);
      setInterimTranscript('');
      return;
    }
    const recognition = startSpeechRecognition({
      lang: voiceLangFromLocale(locale, voiceLang),
      onInterim: (text) => setInterimTranscript(text),
      onFinal: (text) => {
        setInterimTranscript('');
        if (useVoiceStore.getState().autoSendVoice && !abortRef.current) {
          sendPromptRef.current(text);
        } else {
          setInput((prev) => (prev ? `${prev} ${text}` : text));
        }
      },
      onError: (message) => {
        if (message) toast(message, 'error');
      },
      onEnd: () => {
        recognitionRef.current = null;
        setListening(false);
        setInterimTranscript('');
      },
    });
    if (!recognition) {
      toast('Voice input is not supported in this browser. Try Chrome or Edge, or type your question.', 'error');
      return;
    }
    stopSpeaking();
    setSpeakingMsgId(null);
    recognitionRef.current = recognition;
    setListening(true);
    setInterimTranscript('');
  };

  const handleSpeak = (msg: MessageItem) => {
    if (speakingMsgId === msg.id) {
      stopSpeaking();
      setSpeakingMsgId(null);
      return;
    }
    const started = speakText(msg.content, {
      lang: voiceLangFromLocale(locale, voiceLang),
      rate: speechRate,
      onStart: () => setSpeakingMsgId(msg.id),
      onEnd: () => setSpeakingMsgId(null),
      onError: () => setSpeakingMsgId(null),
    });
    if (!started) {
      toast('Text-to-speech is not supported in this browser.', 'error');
    }
  };

  const exportConversation = () => {
    if (messages.length === 0) return;
    const lines = [`# ${conversation?.title || 'Conversation'}`, ''];
    for (const m of messages) {
      lines.push(`## ${m.role === 'user' ? 'You' : 'Assistant'}`, '', m.content, '');
      if (m.citations?.length) {
        lines.push(
          'Sources:',
          ...m.citations.map((c) =>
            `- [${c.index}] ${c.filename}${c.page_number > 0 ? ` (p. ${c.page_number})` : ''}${c.url ? ` â€” ${c.url}` : ''}`,
          ),
          '',
        );
      }
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(conversation?.title || 'conversation').replace(/[^a-z0-9-_]+/gi, '-').slice(0, 60) || 'conversation'}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleRegenerate = () => {
    if (streaming || !id || messages.length === 0) return;
    // Remove trailing assistant message(s) from local view
    const lastUserIdx = [...messages].map((m) => m.role).lastIndexOf('user');
    if (lastUserIdx === -1) return;
    const truncated = messages.slice(0, lastUserIdx + 1);
    setMessages(truncated);
    runStream('', id, '/api/chat/regenerate');
  };

  const handleFileUpload = async (files: FileList | null) => {
    if (!files || !files.length) return;
    for (const file of Array.from(files)) {
      setUploadingDoc({ name: file.name, pct: 0 });
      try {
        const doc = await uploadDocument(
          file,
          { chunkSize: 1000, chunkOverlap: 150 },
          (pct) => setUploadingDoc({ name: file.name, pct }),
        );
        setAttachedFiles((prev) => [...prev, doc]);
        setSelectedDocIds((prev) => (prev.includes(doc.id) ? prev : [...prev, doc.id]));
        queryClient.invalidateQueries({ queryKey: ['documents'] });
      } catch (e: any) {
        toast(e?.message || 'Upload failed', 'error');
      } finally {
        setUploadingDoc(null);
      }
    }
  };

  const toggleDoc = (docId: string) => {
    setSelectedDocIds((prev) => (prev.includes(docId) ? prev.filter((x) => x !== docId) : [...prev, docId]));
  };

  const openCitations = (cites: Citation[], index?: number) => {
    setActiveCitations(cites);
    setActiveCitationIndex(index ?? cites[0]?.index ?? null);
    setCitationsPanelOpen(true);
  };

  const copyText = async (text: string, msgId: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(msgId);
      setTimeout(() => setCopiedId(null), 1500);
    } catch {
      toast('Could not copy to clipboard. Check browser permissions.', 'error');
    }
  };

  const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant');

  return (
    <div className="flex h-full flex-col lg:flex-row">
      <div className="flex flex-1 flex-col min-w-0">
        {/* Subtle conversation header */}
        <div className="mx-auto flex w-full max-w-3xl items-center justify-between px-4 pb-1 pt-2">
          <p className="truncate text-xs text-muted-foreground">
            {conversation?.title || (id ? '' : t(locale, 'New conversation', 'à¤¨à¤ˆ à¤¬à¤¾à¤¤à¤šà¥€à¤¤'))}
          </p>
          {id && (
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={exportConversation}
                disabled={messages.length === 0}
                aria-label="Export conversation as Markdown"
                title="Export conversation as Markdown"
                data-testid="export-chat-button"
                className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40"
              >
                <Download className="h-3.5 w-3.5" /> Export
              </button>
              <button
                type="button"
                onClick={async () => {
                  const title = window.prompt('Rename conversation', conversation?.title || '');
                  if (title && title.trim()) {
                    await api(`/api/conversations/${id}`, { method: 'PATCH', body: JSON.stringify({ title: title.trim() }) });
                    queryClient.invalidateQueries({ queryKey: ['conversations'] });
                    queryClient.invalidateQueries({ queryKey: ['conversation', id] });
                  }
                }}
                className="rounded px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                Rename
              </button>
            </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto px-4">
          <div className="mx-auto max-w-3xl space-y-8 py-6">
            {messages.length === 0 && !streaming && (
              <div className="pt-16 text-center">
                <h1 className="text-2xl font-semibold">
                  {t(locale, 'Ask your knowledge base', 'à¤…à¤ªà¤¨à¥‡ à¤¨à¥‰à¤²à¥‡à¤œ à¤¬à¥‡à¤¸ à¤¸à¥‡ à¤ªà¥‚à¤›à¥‡à¤‚')}
                </h1>
                <p className="mx-auto mt-3 max-w-md text-sm text-muted-foreground">
                  {t(
                    locale,
                    'Ask in English or Hindi. Answers cite exact documents and page numbers from your uploaded files.',
                    'à¤…à¤‚à¤—à¥à¤°à¥‡à¤œà¤¼à¥€ à¤¯à¤¾ à¤¹à¤¿à¤‚à¤¦à¥€ à¤®à¥‡à¤‚ à¤ªà¥‚à¤›à¥‡à¤‚à¥¤ à¤‰à¤¤à¥à¤¤à¤° à¤†à¤ªà¤•à¥‡ à¤¦à¤¸à¥à¤¤à¤¾à¤µà¥‡à¤œà¤¼à¥‹à¤‚ à¤”à¤° à¤ªà¥‡à¤œ à¤¨à¤‚à¤¬à¤° à¤¸à¥‡ à¤¸à¥à¤°à¥‹à¤¤ à¤¸à¤¹à¤¿à¤¤ à¤†à¤à¤‚à¤—à¥‡à¥¤',
                  )}
                </p>
              </div>
            )}

            {messages.map((m) => (
              <div key={m.id} data-testid={`message-${m.role}`}>
                {m.role === 'user' ? (
                  <div>
                    <div className="mb-1 text-xs font-semibold text-muted-foreground">You</div>
                    <p className="whitespace-pre-wrap text-[15px] font-normal max-w-reading">{m.content}</p>
                  </div>
                ) : (
                  <div className="group">
                    <div className="mb-1.5 flex items-center justify-between">
                      <span className="text-xs font-semibold text-accent">Assistant</span>
                      <div className="flex items-center gap-2">
                        {(m.model === 'retrieval-only' || m.used_fallback) && (
                          <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-400" data-testid="fallback-badge">
                            Extractive fallback
                          </span>
                        )}
                        {m.model && <span className="text-[11px] text-muted-foreground">{m.model}</span>}
                      </div>
                    </div>
                    <MarkdownContent
                      content={m.content}
                      citations={m.citations}
                      onCitationClick={(idx) => openCitations(m.citations, idx)}
                    />
                    <div className="mt-3 flex flex-wrap items-center gap-3">
                      {m.citations && m.citations.length > 0 && (
                        <button
                          type="button"
                          onClick={() => openCitations(m.citations)}
                          className="text-xs font-semibold text-accent hover:underline"
                        >
                          {m.citations.length} source{m.citations.length > 1 ? 's' : ''}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => copyText(m.content, m.id)}
                        aria-label="Copy answer"
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                      >
                        {copiedId === m.id ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                        {copiedId === m.id ? 'Copied' : 'Copy'}
                      </button>
                      {isSpeechSynthesisSupported() && (
                        <button
                          type="button"
                          onClick={() => handleSpeak(m)}
                          aria-label={speakingMsgId === m.id ? 'Stop reading answer' : 'Read answer aloud'}
                          title={speakingMsgId === m.id ? 'Stop reading' : 'Read aloud'}
                          data-testid="voice-speak-button"
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                        >
                          {speakingMsgId === m.id ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
                          {speakingMsgId === m.id ? 'Stop' : 'Listen'}
                        </button>
                      )}
                      <VerificationPanel messageId={m.id} />
                      {lastAssistant?.id === m.id && !streaming && id && (
                        <button
                          type="button"
                          onClick={handleRegenerate}
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                        >
                          <RotateCcw className="h-3.5 w-3.5" /> Regenerate
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </div>
            ))}

            {streaming && (
              <div>
                <div className="mb-1.5 flex items-center gap-2">
                  <span className="text-xs font-semibold text-accent">Assistant</span>
                  <span className="text-[11px] text-muted-foreground animate-pulse">Generatingâ€¦</span>
                </div>
                {streamCitations.length > 0 && (
                  <button
                    type="button"
                    onClick={() => openCitations(streamCitations)}
                    className="mb-2 text-xs font-semibold text-accent hover:underline"
                  >
                    View {streamCitations.length} sources
                  </button>
                )}
                {streamText ? (
                  <MarkdownContent content={streamText} citations={streamCitations} onCitationClick={(idx) => openCitations(streamCitations, idx)} />
                ) : (
                  <p role="status" data-testid="chat-stream-status" className="text-sm text-muted-foreground">
                    {{
                      searching: 'Checking your documentsâ€¦',
                      loading_search_model: 'Loading the document search modelâ€¦',
                      waiting_for_model: 'Waiting for the AI to replyâ€¦',
                      retrying_provider: 'Trying a backup modelâ€¦',
                      retrying_after_rate_limit: 'Provider rate limit reached. Trying the backupâ€¦',
                    }[streamStage]}
                  </p>
                )}
                {streamVerification && (
                  <p className="mt-2 text-xs text-muted-foreground">
                    Source check: {Math.round((streamVerification.coverage_score ?? 0) * 100)}% coverage Â·{' '}
                    {(streamVerification.unsupported?.length ?? 0)} unsupported claim(s)
                  </p>
                )}
              </div>
            )}

            {errorBanner && (
              <div role="alert" className="rounded-md bg-red-500/10 px-4 py-3 text-sm text-danger" data-testid="chat-error">
                {errorBanner}
              </div>
            )}

            {!streaming && /fallback/i.test(errorBanner || '') && (
              <div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-800 dark:text-amber-300" data-testid="chat-fallback-signal">
                {errorBanner}
              </div>
            )}

            {followUps.length > 0 && !streaming && (
              <div className="flex flex-wrap gap-2 pt-2">
                {followUps.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => {
                      setMessages((prev) => [...prev, { id: `local-${Date.now()}`, role: 'user', content: q, citations: [], created_at: new Date().toISOString() }]);
                      runStream(q, id || null);
                    }}
                    className="rounded-full bg-muted px-3 py-1 text-xs text-foreground hover:bg-accent-soft hover:text-accent"
                  >
                    {q}
                  </button>
                ))}
              </div>
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        {/* Composer */}
        <div className="px-4 pb-5 pt-2">
          <div className="mx-auto max-w-3xl">
            {listening && (
              <div
                data-testid="voice-listening-indicator"
                role="status"
                className="mb-2 flex items-center justify-between gap-3 rounded-md border border-accent/40 bg-accent-soft px-3 py-2 text-xs"
              >
                <span className="flex items-center gap-2 text-accent">
                  <span className="h-2 w-2 animate-pulse rounded-full bg-accent" />
                  {t(
                    locale,
                    `Listeningâ€¦ (${voiceLangFromLocale(locale, voiceLang)})`,
                    `à¤¸à¥à¤¨ à¤°à¤¹à¤¾ à¤¹à¥‚à¤â€¦ (${voiceLangFromLocale(locale, voiceLang)})`,
                  )}
                  {interimTranscript && <span className="truncate text-foreground">â€œ{interimTranscript}â€</span>}
                </span>
                <button
                  type="button"
                  onClick={handleToggleMic}
                  data-testid="voice-stop-listening"
                  className="shrink-0 font-semibold text-accent hover:underline"
                >
                  {t(locale, 'Stop', 'à¤°à¥‹à¤•à¥‡à¤‚')}
                </button>
              </div>
            )}
            {speakingMsgId && (
              <div
                data-testid="voice-speaking-indicator"
                role="status"
                className="mb-2 flex items-center justify-between gap-3 rounded-md border border-border bg-muted px-3 py-2 text-xs"
              >
                <span className="flex items-center gap-2 text-muted-foreground">
                  <Volume2 className="h-3.5 w-3.5 text-accent" />
                  {t(locale, 'Reading answer aloudâ€¦', 'à¤‰à¤¤à¥à¤¤à¤° à¤ªà¤¢à¤¼à¤¾ à¤œà¤¾ à¤°à¤¹à¤¾ à¤¹à¥ˆâ€¦')}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    stopSpeaking();
                    setSpeakingMsgId(null);
                  }}
                  data-testid="voice-stop-speaking"
                  className="shrink-0 font-semibold text-accent hover:underline"
                >
                  {t(locale, 'Stop speaking', 'à¤†à¤µà¤¾à¤œà¤¼ à¤°à¥‹à¤•à¥‡à¤‚')}
                </button>
              </div>
            )}
            {(selectedDocIds.length > 0 || attachedFiles.length > 0) && (
              <div className="mb-2 flex flex-wrap gap-1.5">
                {selectedDocIds.slice(0, 6).map((did) => {
                  const d = allDocs.find((x) => x.id === did) || attachedFiles.find((x) => x.id === did);
                  return (
                    <Badge key={did} variant="accent">
                      <span className="max-w-[160px] truncate">{d?.filename || 'Selected doc'}</span>
                      <button type="button" onClick={() => toggleDoc(did)} aria-label="Remove document filter">
                        <X className="h-3 w-3" />
                      </button>
                    </Badge>
                  );
                })}
                {selectedDocIds.length > 6 && <Badge>+{selectedDocIds.length - 6}</Badge>}
              </div>
            )}
            {uploadingDoc && (
              <div className="mb-2 space-y-1">
                <p className="text-xs text-muted-foreground">Uploading {uploadingDoc.name}â€¦ {uploadingDoc.pct}%</p>
                <div className="h-1 w-full bg-muted">
                  <div className="h-1 bg-accent transition-all duration-fast" style={{ width: `${uploadingDoc.pct}%` }} />
                </div>
              </div>
            )}

            <div className="rounded-lg border border-border bg-background p-3 focus-within:border-accent">
              <Textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                placeholder={t(locale, 'Ask a question (English / à¤¹à¤¿à¤‚à¤¦à¥€)â€¦', 'à¤…à¤ªà¤¨à¤¾ à¤ªà¥à¤°à¤¶à¥à¤¨ à¤²à¤¿à¤–à¥‡à¤‚ (à¤¹à¤¿à¤‚à¤¦à¥€ / English)â€¦')}
                rows={2}
                className="border-0 bg-transparent p-1 focus-visible:border-transparent min-h-[52px] resize-none"
                data-testid="chat-input"
              />
              <div className="mt-2 flex items-center justify-between">
                <div className="flex items-center gap-1">
                  <input
                    ref={fileInputRef}
                    type="file"
                    className="hidden"
                    multiple
                    accept=".pdf,.docx,.txt,.md,.csv,.xlsx"
                    onChange={(e) => handleFileUpload(e.target.files)}
                  />
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    aria-label="Upload document"
                    className="rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
                    title="Upload a document"
                  >
                    <Paperclip className="h-4 w-4" />
                  </button>

                  <button
                    type="button"
                    onClick={handleToggleMic}
                    disabled={!isSpeechRecognitionSupported() || streaming}
                    aria-label={listening ? 'Stop voice input' : 'Voice input'}
                    title={
                      isSpeechRecognitionSupported()
                        ? t(locale, 'Speak your question (English / à¤¹à¤¿à¤‚à¤¦à¥€)', 'à¤ªà¥à¤°à¤¶à¥à¤¨ à¤¬à¥‹à¤²à¥‡à¤‚ (à¤¹à¤¿à¤‚à¤¦à¥€ / English)')
                        : 'Voice input requires Chrome or Edge with microphone access'
                    }
                    data-testid="voice-mic-button"
                    className={`rounded-md p-2 hover:bg-muted disabled:cursor-not-allowed disabled:opacity-40 ${
                      listening ? 'bg-accent-soft text-accent' : 'text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                  </button>

                  <button
                    type="button"
                    onClick={() => setPickerOpen(true)}
                    className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                    data-testid="knowledge-selector-button"
                  >
                    <BookOpen className="h-3.5 w-3.5" />
                    {selectedDocIds.length === 0
                      ? t(locale, 'Whole knowledge base', 'à¤ªà¥‚à¤°à¤¾ à¤¨à¥‰à¤²à¥‡à¤œ à¤¬à¥‡à¤¸')
                      : `${selectedDocIds.length} document${selectedDocIds.length > 1 ? 's' : ''}`}
                  </button>

                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <button
                        type="button"
                        className="flex items-center gap-1 rounded-md px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                        data-testid="model-selector-button"
                      >
                        {provider === 'auto' ? 'Auto model' : provider === 'gemini' ? 'Gemini' : 'Groq'}
                        <ChevronDown className="h-3 w-3" />
                      </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="start">
                      <DropdownMenuItem onClick={() => setProvider('auto')}>Auto (fallback enabled)</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => setProvider('gemini')}>Gemini (primary)</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => setProvider('groq')}>Groq</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>

                {streaming ? (
                  <Button variant="secondary" size="icon" onClick={handleStop} aria-label="Stop generation" data-testid="stop-button">
                    <Square className="h-4 w-4" />
                  </Button>
                ) : (
                  <Button size="icon" onClick={handleSend} disabled={!input.trim()} aria-label="Send message" data-testid="send-button">
                    <Send className="h-4 w-4" />
                  </Button>
                )}
              </div>
            </div>
            <p className="mt-1.5 text-center text-[11px] text-muted-foreground">
              Ask general questions or ask about your documents. Answers that use documents include page-level citations.
            </p>
          </div>
        </div>
      </div>

      {citationsPanelOpen && (
        <CitationPanel
          citations={activeCitations}
          activeIndex={activeCitationIndex}
          onSelect={setActiveCitationIndex}
          onClose={() => setCitationsPanelOpen(false)}
        />
      )}

      {/* Knowledge selector dialog */}
      <DialogPrimitive.Root open={pickerOpen} onOpenChange={setPickerOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/40" />
          <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 w-full max-w-md -translate-x-1/2 -translate-y-1/2 rounded-lg bg-background p-6 shadow-dialog border border-border">
            <DialogPrimitive.Title className="text-base font-semibold">Choose knowledge scope</DialogPrimitive.Title>
            <p className="mt-1 text-xs text-muted-foreground">Leave none selected to search your entire knowledge base.</p>
            <div className="mt-4 max-h-72 overflow-y-auto space-y-2">
              {allDocs.length === 0 && <p className="text-sm text-muted-foreground">No documents uploaded yet.</p>}
              {allDocs.map((doc) => (
                <label key={doc.id} className="flex cursor-pointer items-center gap-3 rounded-md p-2 hover:bg-muted">
                  <input
                    type="checkbox"
                    checked={selectedDocIds.includes(doc.id)}
                    onChange={() => toggleDoc(doc.id)}
                    className="accent-teal-700 h-4 w-4"
                  />
                  <FileText className="h-4 w-4 text-muted-foreground shrink-0" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm">{doc.filename}</p>
                    <p className="text-[11px] text-muted-foreground">{doc.status}</p>
                  </div>
                </label>
              ))}
            </div>
            <div className="mt-5 flex justify-between">
              <Button variant="ghost" size="sm" onClick={() => setSelectedDocIds([])}>Clear selection</Button>
              <Button size="sm" onClick={() => setPickerOpen(false)}>Done</Button>
            </div>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </div>
  );
}

function VerificationPanel({ messageId }: { messageId: string }) {
  const [open, setOpen] = useState(false);
  const report = useQuery({
    queryKey: ['verification', messageId],
    enabled: open && /^[0-9a-f-]{36}$/i.test(messageId),
    retry: false,
    queryFn: () => api<any>(`/api/verification/${messageId}`),
  });
  const data = report.data;
  return (
    <div className="inline-block">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
        data-testid="verification-toggle"
      >
        <CheckIcon className="h-3.5 w-3.5" /> Source check
      </button>
      {open && (
        <div className="mt-2 rounded-md border border-border bg-surface p-3 text-xs space-y-2">
          {report.isLoading && <p className="text-muted-foreground">Loading verificationâ€¦</p>}
          {report.isError && <p className="text-muted-foreground">No stored verification for this answer.</p>}
          {data && (
            <>
              <div className="flex flex-wrap gap-3">
                <span>Coverage: <strong>{Math.round((data.coverage_score ?? 0) * 100)}%</strong></span>
                <span>Retrieval confidence: <strong>{Math.round((data.retrieval_confidence ?? 0) * 100)}%</strong></span>
                <span>Unsupported: <strong>{data.unsupported?.length ?? 0}</strong></span>
                <span>Conflicts: <strong>{data.conflicts?.length ?? 0}</strong></span>
              </div>
              {data.evidence?.length > 0 && (
                <div className="space-y-1">
                  <div className="font-semibold">Evidence</div>
                  {data.evidence.slice(0, 4).map((e: any, i: number) => (
                    <div key={i} className="text-muted-foreground">
                      {e.filename || 'Source'}{e.page_number ? ` p.${e.page_number}` : ''}: {(e.snippet || '').slice(0, 180)}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
