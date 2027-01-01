import React, { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { Mic, MicOff, Send } from 'lucide-react';
import { api } from '@/api/client';
import { useVoiceStore } from '@/stores/voiceStore';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { useToast } from '@/components/ui/toast';

export function VoicePage() {
  const { toast } = useToast();
  const navigate = useNavigate();
  const { voiceLang, autoSpeak, speechRate } = useVoiceStore();
  const [text, setText] = useState('');
  const [messages, setMessages] = useState<Array<{role:string;text:string;citations?:any[]}>>([]);
  const [listening, setListening] = useState(false);
  const recognitionRef = useRef<any>(null);

  const respond = useMutation({
    mutationFn: async (transcript: string) => {
      const lang = voiceLang === 'auto' ? 'auto' : voiceLang === 'hi-IN' ? 'hi' : 'en';
      const cmd = await api<any>('/api/voice/command', { method: 'POST', body: JSON.stringify({ transcript, language: lang }) });
      if (cmd.action === 'navigate' && cmd.target) return { kind: 'navigate', reply: cmd.reply, target: cmd.target };
      return { kind: 'answer', ...(await api<any>('/api/voice/respond', { method: 'POST', body: JSON.stringify({ transcript, language: lang }) })) };
    },
    onSuccess: (r, transcript) => {
      if (r.kind === 'navigate') {
        setMessages((m) => [...m, { role: 'user', text: transcript }, { role: 'assistant', text: r.reply }]);
        navigate(r.target);
        return;
      }
      setMessages((m) => [...m, { role: 'user', text: transcript }, { role: 'assistant', text: r.answer, citations: r.citations }]);
      if (autoSpeak && 'speechSynthesis' in window && r.answer) {
        const u = new SpeechSynthesisUtterance(r.answer);
        u.lang = r.language === 'hi' ? 'hi-IN' : 'en-US';
        u.rate = speechRate;
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(u);
      }
    },
    onError: (e: any) => toast(e.message, 'error'),
  });

  const startListening = () => {
    const SR: any = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) { toast('Browser speech recognition is not available in this browser.', 'error'); return; }
    const rec = new SR();
    rec.lang = voiceLang === 'auto' ? 'en-IN' : voiceLang;
    rec.interimResults = false;
    rec.onresult = (ev: any) => {
      const transcript = ev.results?.[0]?.[0]?.transcript;
      if (transcript) { setText(transcript); respond.mutate(transcript); }
    };
    rec.onerror = () => setListening(false);
    rec.onend = () => setListening(false);
    recognitionRef.current = rec;
    setListening(true);
    rec.start();
  };

  const stopListening = () => { recognitionRef.current?.stop?.(); setListening(false); };

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-6">
      <div><h1 className="flex items-center gap-2 text-2xl font-semibold"><Mic size={22} className="text-accent"/>Voice Assistant</h1>
      <p className="text-sm text-muted-foreground">Speak or type. Voice uses browser speech APIs when available; transcripts are stored only as chat metadata (no audio stored).</p></div>
      <Card><CardHeader><CardTitle>Conversation</CardTitle></CardHeader><CardContent className="space-y-3">
        <div className="space-y-3 max-h-[420px] overflow-auto">
          {messages.map((m,i)=>(<div key={i} className={`rounded-md p-3 text-sm ${m.role==='user'?'bg-accent-soft':'bg-muted'}`}><div className="font-medium mb-1">{m.role === 'user' ? 'You' : 'Assistant'}</div><div className="whitespace-pre-wrap">{m.text}</div>{m.citations?.length ? <div className="mt-2 text-xs text-muted-foreground">Sources: {m.citations.map((c:any)=>`[${c.index}] ${c.filename} p.${c.page_number}`).join(', ')}</div> : null}</div>))}
          {!messages.length && <p className="text-sm text-muted-foreground">No voice conversation yet.</p>}
        </div>
        <div className="flex gap-2">
          <Button variant={listening?'danger':'secondary'} onClick={listening?stopListening:startListening}>{listening?<MicOff size={16} className="mr-2"/>:<Mic size={16} className="mr-2"/>}{listening?'Stop':'Speak'}</Button>
          <Input value={text} onChange={(e)=>setText(e.target.value)} placeholder="Or type a voice command/question..." onKeyDown={(e)=>{ if(e.key==='Enter' && text.trim()){ respond.mutate(text.trim()); setText(''); } }} />
          <Button aria-label="Send question" onClick={()=>{ if(text.trim()){ respond.mutate(text.trim()); setText(''); } }} disabled={respond.isPending || !text.trim()}><Send size={16}/></Button>
        </div>
      </CardContent></Card>
    </div>
  );
}
