import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api, downloadProtectedFile } from '@/api/client';
import type { StatsOverview, User } from '@/lib/types';
import { formatBytes } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Select } from '@/components/ui/select';
import { useAuthStore } from '@/stores/authStore';
import { t, useUIStore } from '@/stores/uiStore';
import { useVoiceStore } from '@/stores/voiceStore';
import { isSpeechRecognitionSupported, isSpeechSynthesisSupported } from '@/lib/voice';
import { useToast } from '@/components/ui/toast';

export function SettingsPage() {
  const { user, setUser, clearAuth, accessToken, refreshToken } = useAuthStore();
  const { theme, setTheme, locale, setLocale } = useUIStore();
  const { voiceLang, autoSpeak, autoSendVoice, speechRate, setVoiceLang, setAutoSpeak, setAutoSendVoice, setSpeechRate } =
    useVoiceStore();
  const { toast } = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [displayName, setDisplayName] = useState(user?.profile?.display_name || '');
  const [bio, setBio] = useState(user?.profile?.bio || '');
  const [profileLocale, setProfileLocale] = useState(user?.profile?.locale || 'en');
  const [chunkSize, setChunkSize] = useState(String((user?.profile?.preferences as any)?.chunk_size || 1000));
  const [chunkOverlap, setChunkOverlap] = useState(String((user?.profile?.preferences as any)?.chunk_overlap || 150));

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [deletePassword, setDeletePassword] = useState('');
  const [deleteConfirm, setDeleteConfirm] = useState('');

  useEffect(() => {
    if (user?.profile) {
      setDisplayName(user.profile.display_name || '');
      setBio(user.profile.bio || '');
      setProfileLocale(user.profile.locale || 'en');
    }
  }, [user?.id]);

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const updated = await api<User>('/api/users/me/profile', {
        method: 'PATCH',
        body: JSON.stringify({
          display_name: displayName,
          bio,
          locale: profileLocale,
          preferences: {
            chunk_size: Math.min(8000, Math.max(200, Math.round(Number(chunkSize) || 1000))),
            chunk_overlap: Math.min(4000, Math.max(0, Math.round(Number(chunkOverlap) || 0))),
          },
        }),
      });
      setUser(updated);
      setLocale(profileLocale === 'hi' ? 'hi' : 'en');
      toast('Profile saved', 'success');
    } catch (err: any) {
      toast(err.message, 'error');
    }
  };

  const changePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await api<{ message: string }>('/api/users/me/change-password', {
        method: 'POST',
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
      });
      setCurrentPassword('');
      setNewPassword('');
      toast(res.message, 'success');
    } catch (err: any) {
      toast(err.message, 'error');
    }
  };

  const deleteAccount = async () => {
    try {
      await api('/api/users/me', {
        method: 'DELETE',
        body: JSON.stringify({ password: deletePassword }),
      });
      clearAuth();
      navigate('/login');
    } catch (err: any) {
      toast(err.message, 'error');
    }
  };

  return (
    <div className="mx-auto max-w-2xl px-4 py-6 space-y-8">
      <div>
        <h1 className="text-xl font-semibold">{t(locale, 'Settings', 'सेटिंग्स')}</h1>
        <p className="text-sm text-muted-foreground">{user?.email}</p>
      </div>

      {/* Profile */}
      <form onSubmit={saveProfile} className="space-y-4 rounded-md border border-border p-5">
        <h2 className="text-base font-semibold">Profile & preferences</h2>
        <div className="space-y-1.5">
          <label className="text-xs font-semibold text-muted-foreground">Display name</label>
          <Input value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <label className="text-xs font-semibold text-muted-foreground">Bio / notes about you</label>
          <Textarea value={bio} onChange={(e) => setBio(e.target.value)} rows={2} />
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-muted-foreground">Answer language</label>
            <Select value={profileLocale} onChange={(e) => setProfileLocale(e.target.value)}>
              <option value="en">English</option>
              <option value="hi">हिंदी</option>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-muted-foreground">Default chunk size</label>
            <Input type="number" min={200} max={8000} value={chunkSize} onChange={(e) => setChunkSize(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-muted-foreground">Default overlap</label>
            <Input type="number" min={0} max={4000} value={chunkOverlap} onChange={(e) => setChunkOverlap(e.target.value)} />
          </div>
        </div>
        <Button type="submit">Save profile</Button>
      </form>

      {/* Appearance */}
      <div className="space-y-4 rounded-md border border-border p-5">
        <h2 className="text-base font-semibold">Appearance & interface language</h2>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm text-muted-foreground">Theme:</span>
          <Button variant={theme === 'light' ? 'default' : 'outline'} size="sm" onClick={() => setTheme('light')}>
            Light
          </Button>
          <Button variant={theme === 'dark' ? 'default' : 'outline'} size="sm" onClick={() => setTheme('dark')}>
            Dark
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm text-muted-foreground">UI language / इंटरफ़ेस भाषा:</span>
          <Button variant={locale === 'en' ? 'default' : 'outline'} size="sm" onClick={() => setLocale('en')}>
            English
          </Button>
          <Button variant={locale === 'hi' ? 'default' : 'outline'} size="sm" onClick={() => setLocale('hi')}>
            हिंदी
          </Button>
        </div>
      </div>

      {/* Voice assistant */}
      <div className="space-y-4 rounded-md border border-border p-5" data-testid="voice-settings">
        <div>
          <h2 className="text-base font-semibold">{t(locale, 'Voice assistant', 'वॉइस सहायक')}</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            {t(
              locale,
              "Speak questions in English or Hindi and listen to answers using your browser's built-in speech features. Audio is processed on your device — no recordings are stored or sent to our backend.",
              'अंग्रेज़ी या हिंदी में प्रश्न बोलें और उत्तर सुनें। आवाज़ आपके ब्राउज़र में संसाधित होती है — कोई रिकॉर्डिंग सहेजी या भेजी नहीं जाती।',
            )}
          </p>
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-muted-foreground">{t(locale, 'Voice input language', 'आवाज़ की भाषा')}</label>
            <Select value={voiceLang} onChange={(e) => setVoiceLang(e.target.value as typeof voiceLang)} data-testid="voice-lang-select">
              <option value="auto">Auto (follow interface language)</option>
              <option value="en-US">English (US)</option>
              <option value="hi-IN">हिंदी (India)</option>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-muted-foreground">Speaking speed: {speechRate.toFixed(1)}×</label>
            <input
              type="range"
              min={0.7}
              max={1.5}
              step={0.1}
              value={speechRate}
              onChange={(e) => setSpeechRate(Number(e.target.value))}
              className="w-full accent-teal-700"
              data-testid="voice-rate-slider"
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-5 text-sm">
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={autoSendVoice}
              onChange={(e) => setAutoSendVoice(e.target.checked)}
              className="accent-teal-700 h-4 w-4"
              data-testid="voice-auto-send"
            />
            {t(locale, 'Send voice transcript automatically', 'बोले गए प्रश्न स्वतः भेजें')}
          </label>
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={autoSpeak}
              onChange={(e) => setAutoSpeak(e.target.checked)}
              className="accent-teal-700 h-4 w-4"
              data-testid="voice-auto-speak"
            />
            {t(locale, 'Read answers aloud automatically', 'उत्तर स्वतः पढ़कर सुनाएँ')}
          </label>
        </div>
        <p className="text-xs text-muted-foreground">
          {isSpeechRecognitionSupported() && isSpeechSynthesisSupported()
            ? 'Voice input and output are available in this browser.'
            : 'Voice input works best in Chrome or Edge with microphone permission; other browsers can still use text chat.'}
        </p>
      </div>

      {/* Index maintenance */}
      <div className="space-y-3 rounded-md border border-border p-5">
        <h2 className="text-base font-semibold">Search index maintenance</h2>
        <p className="text-xs text-muted-foreground">
          If you changed the embedding model on the server, re-embed your library so searches and citations use the new vectors. Your
          original uploaded files are untouched; only derived chunks and embeddings are rebuilt.
        </p>
        <Button
          variant="secondary"
          size="sm"
          data-testid="reembed-library-button"
          onClick={async () => {
            if (!window.confirm('Rebuild search embeddings for all ready documents? Your original files stay intact.')) return;
            try {
              const res = await api<{ queued: number }>('/api/documents/reembed', { method: 'POST' });
              toast(`Re-embedding ${res.queued} document${res.queued === 1 ? '' : 's'} in the background.`, 'success');
              queryClient.invalidateQueries({ queryKey: ['documents'] });
            } catch (err: any) {
              toast(err.message, 'error');
            }
          }}
        >
          Re-embed my documents
        </Button>
      </div>

      {/* Security, privacy & observability */}
      <div className="space-y-3 rounded-md border border-border p-5">
        <h2 className="text-base font-semibold">Security, privacy & provider health</h2>
        <p className="text-xs text-muted-foreground">
          Export everything you own, purge derived indexes and caches while keeping uploaded originals, and inspect provider telemetry and audit events.
        </p>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={async () => {
            try {
              await downloadProtectedFile('/api/security/export', `personal-rag-export-${new Date().toISOString().slice(0, 10)}.json`);
              toast('Data export downloaded', 'success');
            } catch (err: any) { toast(err.message, 'error'); }
          }}>Export my data</Button>
          <Button variant="outline" size="sm" onClick={async () => {
            if (!window.confirm('Purge derived chunks, embeddings, graph and asset caches? Your original uploaded files remain and will be re-indexed.')) return;
            try {
              const res = await api<{ documents_requeued: number }>('/api/security/derived-data', { method: 'DELETE' });
              const docs = await api<{ items: { id: string }[] }>('/api/documents?page_size=100');
              for (const doc of docs.items || []) {
                await api(`/api/documents/${doc.id}/reprocess`, { method: 'POST' });
              }
              toast(`Purged derived data; ${res.documents_requeued} document(s) are re-indexing from their originals.`, 'success');
              queryClient.invalidateQueries();
            } catch (err: any) { toast(err.message, 'error'); }
          }}>Purge derived data</Button>
        </div>
        <SecurityHealth />
      </div>

      {/* Password */}
      <form onSubmit={changePassword} className="space-y-4 rounded-md border border-border p-5">
        <h2 className="text-base font-semibold">Change password</h2>
        <Input
          type="password"
          required
          placeholder="Current password"
          autoComplete="current-password"
          value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)}
        />
        <Input
          type="password"
          required
          minLength={8}
          placeholder="New password (min 8 chars)"
          autoComplete="new-password"
          value={newPassword}
          onChange={(e) => setNewPassword(e.target.value)}
        />
        <Button type="submit" variant="secondary">
          Update password
        </Button>
      </form>

      {/* Account deletion */}
      <div className="space-y-4 rounded-md border border-danger/40 p-5">
        <h2 className="text-base font-semibold text-danger">Deactivate account</h2>
        <p className="text-xs text-muted-foreground">
          Your account will be deactivated and your documents marked as deleted (soft-deleted, never silently wiped). This requires your password.
        </p>
        <Input
          type="password"
          placeholder="Confirm password"
          value={deletePassword}
          onChange={(e) => setDeletePassword(e.target.value)}
        />
        <Input
          placeholder='Type "DELETE" to confirm'
          value={deleteConfirm}
          onChange={(e) => setDeleteConfirm(e.target.value)}
          data-testid="delete-confirm-input"
        />
        <Button
          variant="danger"
          disabled={deleteConfirm !== 'DELETE' || !deletePassword || !accessToken}
          onClick={async () => {
            if (refreshToken) {
              try {
                await api('/api/auth/logout', { method: 'POST', body: JSON.stringify({ refresh_token: refreshToken }) });
              } catch {
                // ignore
              }
            }
            await deleteAccount();
          }}
          data-testid="delete-account-button"
        >
          Deactivate my account
        </Button>
      </div>
    </div>
  );
}

export function StatsPage() {
  const { data: stats, isLoading } = useQuery({
    queryKey: ['stats-overview'],
    queryFn: () => api<StatsOverview>('/api/stats/overview'),
    refetchInterval: 10000,
  });

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 space-y-6">
      <div>
        <h1 className="text-xl font-semibold">AI usage & workspace statistics</h1>
        <p className="text-sm text-muted-foreground">Live counts from your workspace and recorded activity.</p>
      </div>
      {isLoading || !stats ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <StatCard label="Ready documents" value={String(stats.documents_ready)} />
            <StatCard label="Total chunks" value={String(stats.chunks)} />
            <StatCard label="Conversations" value={String(stats.conversations)} />
            <StatCard label="Messages" value={String(stats.messages)} />
            <StatCard label="Memories" value={String(stats.memories)} />
            <StatCard label="Searches" value={String(stats.search_calls)} />
            <StatCard label="Chat calls (LLM)" value={String(stats.chat_calls)} />
            <StatCard label="Storage used" value={formatBytes(stats.storage_bytes)} />
          </div>

          <div className="rounded-md border border-border p-5 space-y-2">
            <h2 className="text-base font-semibold">LLM providers</h2>
            {stats.llm_configured ? (
              <p className="text-sm text-accent">
                Connected: {stats.configured_providers.join(', ')} — automatic fallback is active.
                {stats.fallback_calls > 0 && ` Fallback used ${stats.fallback_calls} times.`}
              </p>
            ) : (
              <div className="space-y-2 text-sm text-muted-foreground">
                <p>
                  No LLM API keys configured yet. Retrieval, citations, search, memory heuristics and extractive agents work now; generative
                  synthesis requires a free Gemini or Groq API key.
                </p>
                <p className="text-xs">
                  Add <code className="rounded bg-muted px-1">GEMINI_API_KEY=...</code> and/or{' '}
                  <code className="rounded bg-muted px-1">GROQ_API_KEY=...</code> to <code className="rounded bg-muted px-1">.env</code> and
                  restart the backend.
                </p>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function SecurityHealth() {
  const health = useQuery({ queryKey: ['security-health'], queryFn: () => api<any>('/api/security/provider-health?days=7'), refetchInterval: 30_000 });
  const audit = useQuery({ queryKey: ['security-audit'], queryFn: () => api<any[]>('/api/security/audit?limit=5') });
  const providers = health.data?.providers || {};
  return (
    <div className="space-y-2 text-xs text-muted-foreground">
      <div>
        <span className="font-semibold text-foreground">Providers (7 days): </span>
        {Object.keys(providers).length
          ? Object.entries(providers).map(([name, v]: [string, any]) => `${name}: ${v.requests} req, ${Math.round(v.failure_rate * 100)}% failures`).join(' · ')
          : 'No recorded LLM usage yet.'}
      </div>
      {Object.entries(health.data?.availability || {}).map(([name, state]) => {
        const { status, retry_after_seconds: seconds, backup } = state as {
          status: string;
          retry_after_seconds?: number;
          backup?: { model: string; status: string };
        };
        const label = status === 'rate_limited'
          ? `Rate limit reached. Retry in about ${Math.ceil((seconds ?? 0) / 60)} min.`
          : status === 'credentials_rejected'
            ? 'Credentials rejected'
            : status === 'configured' ? 'Configured' : status === 'disabled' ? 'Disabled for chat' : 'Unconfigured';
        return (
          <div key={name}>
            <span className="font-semibold text-foreground">{name}: </span>{label}
            {backup?.status === 'configured' && <span> Backup ready ({backup.model}).</span>}
          </div>
        );
      })}
      <div>
        <span className="font-semibold text-foreground">Recent audit: </span>
        {audit.data?.length
          ? audit.data.map((a) => a.action).join(', ')
          : 'No audit events yet.'}
      </div>
    </div>
  );
}

function StatCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-border p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-xl font-semibold">{value}</p>
    </div>
  );
}
