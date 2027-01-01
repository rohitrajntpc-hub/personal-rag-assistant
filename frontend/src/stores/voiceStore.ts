import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export type VoiceLanguagePreference = 'auto' | 'en-US' | 'hi-IN';

interface VoiceState {
  voiceLang: VoiceLanguagePreference;
  autoSpeak: boolean;
  autoSendVoice: boolean;
  speechRate: number;
  setVoiceLang: (v: VoiceLanguagePreference) => void;
  setAutoSpeak: (v: boolean) => void;
  setAutoSendVoice: (v: boolean) => void;
  setSpeechRate: (v: number) => void;
}

export const useVoiceStore = create<VoiceState>()(
  persist(
    (set) => ({
      voiceLang: 'auto',
      autoSpeak: false,
      autoSendVoice: true,
      speechRate: 1,
      setVoiceLang: (voiceLang) => set({ voiceLang }),
      setAutoSpeak: (autoSpeak) => set({ autoSpeak }),
      setAutoSendVoice: (autoSendVoice) => set({ autoSendVoice }),
      setSpeechRate: (speechRate) => set({ speechRate: Math.min(1.5, Math.max(0.7, speechRate)) }),
    }),
    { name: 'rag-voice-storage' },
  ),
);
