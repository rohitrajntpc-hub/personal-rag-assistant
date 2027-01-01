import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, FileUp, Search, Sparkles } from 'lucide-react';
import { api } from '@/api/client';
import type { StatsOverview } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { t, useUIStore } from '@/stores/uiStore';
import { useAuthStore } from '@/stores/authStore';

export function HomePage() {
  const accessToken = useAuthStore((s) => s.accessToken);
  const [prompt, setPrompt] = useState('');
  const navigate = useNavigate();
  const { locale } = useUIStore();

  const { data: stats } = useQuery({
    queryKey: ['stats-overview'],
    enabled: Boolean(accessToken),
    queryFn: () => api<StatsOverview>('/api/stats/overview'),
  });

  const suggestions = [
    t(locale, 'What are the main topics in my uploaded documents?', 'मेरे अपलोड किए गए दस्तावेज़ों के मुख्य विषय क्या हैं?'),
    t(locale, 'Summarize the key decisions from my notes.', 'मेरे नोट्स से मुख्य निर्णयों का सारांश बताएं।'),
    t(locale, 'Find details about deadlines and important dates.', 'डेडलाइन और महत्वपूर्ण तारीखों के बारे में जानकारी खोजें।'),
    t(locale, 'मेरी फ़ाइलों के आधार पर मुख्य बिंदु हिंदी में बताएं।', 'मेरी फ़ाइलों के आधार पर मुख्य बिंदु हिंदी में बताएं।'),
  ];

  const submit = (value?: string) => {
    const q = (value ?? prompt).trim();
    if (!q) return;
    navigate('/chat', { state: { initialPrompt: q } });
  };

  return (
    <div className="flex min-h-[calc(100vh-3rem)] flex-col items-center justify-center px-4 pb-12">
      <div className="w-full max-w-2xl">
        <div className="text-center">
          <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
            {t(locale, 'What would you like to know?', 'आज आप क्या जानना चाहेंगे?')}
          </h1>
          <p className="mt-3 text-sm text-muted-foreground">
            {t(
              locale,
              'Ask questions in English or Hindi. Every answer is grounded in your own documents with page-level citations.',
              'अंग्रेज़ी या हिंदी में सवाल पूछें। हर उत्तर आपके अपने दस्तावेज़ों और पेज-स्तरीय स्रोतों पर आधारित होता है।',
            )}
          </p>
        </div>

        <div className="mt-8 rounded-lg border border-border bg-background p-4 focus-within:border-accent">
          <Textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            rows={3}
            placeholder={t(
              locale,
              'Ask anything across your knowledge base… (Shift+Enter for new line)',
              'अपने नॉलेज बेस से कुछ भी पूछें… (नई लाइन के लिए Shift+Enter)',
            )}
            className="border-0 bg-transparent focus-visible:border-transparent resize-none text-base"
            data-testid="home-prompt-input"
          />
          <div className="mt-3 flex items-center justify-between">
            <div className="flex items-center gap-4 text-xs text-muted-foreground">
              <button type="button" onClick={() => navigate('/library')} className="flex items-center gap-1 hover:text-accent">
                <FileUp className="h-3.5 w-3.5" />
                {stats ? `${stats.documents_ready} ready docs` : 'Upload docs'}
              </button>
              <button type="button" onClick={() => navigate('/search')} className="flex items-center gap-1 hover:text-accent">
                <Search className="h-3.5 w-3.5" /> Search
              </button>
            </div>
            <Button size="icon" disabled={!prompt.trim()} onClick={() => submit()} aria-label="Send question" data-testid="home-submit">
              <ArrowRight className="h-4 w-4" />
            </Button>
          </div>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-2 sm:grid-cols-2">
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => submit(s)}
              className="rounded-md border border-border bg-transparent px-4 py-3 text-left text-xs text-muted-foreground hover:border-accent hover:text-foreground transition-colors duration-fast"
            >
              {s}
            </button>
          ))}
        </div>

        <div className="mt-8 flex items-center justify-center gap-2 text-xs text-muted-foreground">
          <Sparkles className="h-3.5 w-3.5 text-accent" />
          {stats?.llm_configured
            ? `LLM connected: ${stats.configured_providers.join(' + ')} (automatic fallback enabled)`
            : 'Retrieval works now. Add GEMINI_API_KEY or GROQ_API_KEY to .env to enable AI-generated answers.'}
        </div>
      </div>
    </div>
  );
}
