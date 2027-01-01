/**
 * Browser-native voice assistant helpers (Web Speech API).
 * No audio is sent to the backend, no API key or paid service is required.
 * Supported in Chromium-based browsers (Chrome / Edge); degrades gracefully elsewhere.
 */

export interface RecognitionResult {
  transcript: string;
  isFinal: boolean;
}

export interface RecognitionOptions {
  lang: string;
  onInterim: (text: string) => void;
  onFinal: (text: string) => void;
  onError: (message: string) => void;
  onEnd: () => void;
}

export interface RecognitionHandle {
  stop: () => void;
}

type RecognitionCtor = new () => {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: any) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};

function getRecognitionCtor(): RecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  const w = window as any;
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

export function isSpeechRecognitionSupported(): boolean {
  return getRecognitionCtor() !== null;
}

export function isSpeechSynthesisSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window;
}

export function startSpeechRecognition(options: RecognitionOptions): RecognitionHandle | null {
  const Ctor = getRecognitionCtor();
  if (!Ctor) return null;

  const recognition = new Ctor();
  recognition.lang = options.lang;
  recognition.continuous = false;
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;

  let finalTranscript = '';
  let ended = false;

  recognition.onresult = (event: any) => {
    let interim = '';
    for (let i = event.resultIndex ?? 0; i < event.results.length; i += 1) {
      const result = event.results[i];
      const text: string = result?.[0]?.transcript || '';
      if (result.isFinal) {
        finalTranscript += `${text} `;
      } else {
        interim += text;
      }
    }
    const combined = `${finalTranscript}${interim}`.trim();
    if (combined) options.onInterim(combined);
    if (finalTranscript.trim()) {
      options.onFinal(finalTranscript.trim());
      finalTranscript = '';
    }
  };

  recognition.onerror = (event) => {
    const code = event?.error || 'unknown';
    const messages: Record<string, string> = {
      'not-allowed': 'Microphone permission was denied. Allow microphone access in your browser settings.',
      'service-not-allowed': 'Microphone access is blocked by the browser.',
      'no-speech': 'No speech detected. Please try again and speak closer to the microphone.',
      network: 'Speech recognition service is unavailable right now. You can still type your question.',
    };
    if (code === 'aborted') return;
    if (messages[code]) options.onError(messages[code]);
    else options.onError(`Voice input failed (${code}). You can still type your question.`);
  };

  recognition.onend = () => {
    if (ended) return;
    ended = true;
    if (finalTranscript.trim()) options.onFinal(finalTranscript.trim());
    options.onEnd();
  };

  try {
    recognition.start();
  } catch (err: any) {
    options.onError(err?.message || 'Could not start voice input.');
    return null;
  }

  let stopping = false;
  return {
    stop: () => {
      if (ended || stopping) return;
      stopping = true;
      try {
        // Let onend flush any final transcript and invoke onEnd.
        recognition.stop();
      } catch {
        ended = true;
        options.onEnd();
      }
    },
  };
}

/** Make Markdown answers pleasant to listen to. */
export function stripMarkdownForSpeech(markdown: string, maxChars = 2400): string {
  return markdown
    .replace(/```[\s\S]*?```/g, ' code block omitted ')
    .replace(/\[(\d{1,2})\]\(#cite-\d+\)/g, '')
    .replace(/\s*\[(\d{1,2})\]/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[*_`>#]/g, '')
    .replace(/^\s*[-•]\s*/gm, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, maxChars);
}

export function speakText(
  text: string,
  options: { lang: string; rate: number; onStart?: () => void; onEnd?: () => void; onError?: () => void },
): boolean {
  if (!isSpeechSynthesisSupported()) return false;
  const clean = stripMarkdownForSpeech(text);
  if (!clean) return false;

  const synth = window.speechSynthesis;
  synth.cancel();
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = options.lang;
  utterance.rate = options.rate;

  const voices = synth.getVoices?.() || [];
  const prefix = options.lang.split('-')[0].toLowerCase();
  const match = voices.find((v) => v.lang.toLowerCase() === options.lang.toLowerCase()) ||
    voices.find((v) => v.lang.toLowerCase().startsWith(prefix));
  if (match) utterance.voice = match;

  utterance.onstart = () => options.onStart?.();
  utterance.onend = () => options.onEnd?.();
  utterance.onerror = () => options.onError?.();

  synth.speak(utterance);
  return true;
}

export function stopSpeaking(): void {
  if (isSpeechSynthesisSupported()) {
    window.speechSynthesis.cancel();
  }
}

export function voiceLangFromLocale(locale: 'en' | 'hi', preference: string): string {
  if (preference === 'en-US' || preference === 'hi-IN') return preference;
  return locale === 'hi' ? 'hi-IN' : 'en-US';
}
