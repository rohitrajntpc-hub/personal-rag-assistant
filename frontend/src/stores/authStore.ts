import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { TokenPair, User } from '@/lib/types';

interface AuthState {
  accessToken: string | null;
  refreshToken: string | null;
  user: User | null;
  sessionVersion: number;
  setTokens: (tokens: TokenPair) => void;
  setUser: (user: User | null) => void;
  clearAuth: () => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      accessToken: null,
      refreshToken: null,
      user: null,
      sessionVersion: 0,
      setTokens: (tokens) =>
        set((state) => ({
          accessToken: tokens.access_token,
          refreshToken: tokens.refresh_token,
          user: tokens.user,
          sessionVersion: state.sessionVersion + Number(state.user?.id !== tokens.user.id),
        })),
      setUser: (user) => set((state) => ({
        user,
        sessionVersion: state.sessionVersion + Number(state.user?.id !== user?.id),
      })),
      clearAuth: () => set((state) => ({
        accessToken: null, refreshToken: null, user: null, sessionVersion: state.sessionVersion + 1,
      })),
    }),
    {
      name: 'rag-auth-storage',
      partialize: ({ accessToken, refreshToken, user }) => ({ accessToken, refreshToken, user }),
      merge: (stored, current) => ({ ...current, ...(stored as Partial<AuthState>), sessionVersion: current.sessionVersion }),
    },
  ),
);
