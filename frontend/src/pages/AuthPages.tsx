import React, { useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { TokenPair } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { useAuthStore } from '@/stores/authStore';
import { useUIStore } from '@/stores/uiStore';

function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  const { theme, toggleTheme } = useUIStore();
  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-background px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex items-center justify-between">
          <span className="text-base font-semibold text-accent">Personal AI Assistant</span>
          <button type="button" onClick={toggleTheme} className="text-xs text-muted-foreground hover:text-foreground">
            {theme === 'dark' ? 'Light theme' : 'Dark theme'}
          </button>
        </div>
        <div className="rounded-lg border border-border bg-background p-6">
          <h1 className="text-xl font-semibold">{title}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>
          <div className="mt-6">{children}</div>
        </div>
        {footer && <div className="mt-4 text-center text-sm text-muted-foreground">{footer}</div>}
      </div>
    </div>
  );
}

export function LoginPage() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const { setTokens } = useAuthStore();
  const { setLocale } = useUIStore();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const data = await api<TokenPair>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      });
      queryClient.clear();
      setTokens(data);
      setLocale(data.user.profile?.locale === 'hi' ? 'hi' : 'en');
      const from = (location.state as { from?: string } | null)?.from || '/';
      navigate(from, { replace: true });
    } catch (err: any) {
      setError(err?.message || 'Login failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthLayout
      title="Sign in"
      subtitle="Access your private knowledge base and conversations."
      footer={
        <>
          New here?{' '}
          <Link to="/register" className="font-semibold text-accent hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      <form onSubmit={onSubmit} className="space-y-4" data-testid="login-form">
        {error && (
          <div role="alert" className="rounded-md bg-red-500/10 px-3 py-2 text-sm text-danger">
            {error}
          </div>
        )}
        <div className="space-y-1.5">
          <label htmlFor="login-email" className="text-xs font-semibold text-muted-foreground">
            Email
          </label>
          <Input
            id="login-email"
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <label htmlFor="login-password" className="text-xs font-semibold text-muted-foreground">
              Password
            </label>
            <Link to="/forgot-password" className="text-xs text-accent hover:underline">
              Forgot password?
            </Link>
          </div>
          <Input
            id="login-password"
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Your password"
          />
        </div>
        <Button type="submit" className="w-full" disabled={loading} data-testid="login-submit">
          {loading ? 'Signing in…' : 'Sign in'}
        </Button>
      </form>
    </AuthLayout>
  );
}

export function RegisterPage() {
  const [email, setEmail] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [locale, setLocaleValue] = useState('en');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const { setTokens } = useAuthStore();
  const { setLocale } = useUIStore();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password.length < 8) {
      setError('Password must be at least 8 characters.');
      return;
    }
    setLoading(true);
    try {
      const data = await api<TokenPair>('/api/auth/register', {
        method: 'POST',
        body: JSON.stringify({ email, password, display_name: displayName, locale }),
      });
      queryClient.clear();
      setTokens(data);
      setLocale(locale === 'hi' ? 'hi' : 'en');
      navigate('/', { replace: true });
    } catch (err: any) {
      setError(err?.message || 'Registration failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthLayout
      title="Create your account"
      subtitle="Your documents and memories are isolated to your account."
      footer={
        <>
          Already have an account?{' '}
          <Link to="/login" className="font-semibold text-accent hover:underline">
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={onSubmit} className="space-y-4" data-testid="register-form">
        {error && (
          <div role="alert" className="rounded-md bg-red-500/10 px-3 py-2 text-sm text-danger">
            {error}
          </div>
        )}
        <div className="space-y-1.5">
          <label htmlFor="reg-name" className="text-xs font-semibold text-muted-foreground">
            Display name (optional)
          </label>
          <Input
            id="reg-name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="Rohit"
            maxLength={120}
          />
        </div>
        <div className="space-y-1.5">
          <label htmlFor="reg-email" className="text-xs font-semibold text-muted-foreground">
            Email
          </label>
          <Input
            id="reg-email"
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </div>
        <div className="space-y-1.5">
          <label htmlFor="reg-password" className="text-xs font-semibold text-muted-foreground">
            Password (min 8 characters)
          </label>
          <Input
            id="reg-password"
            type="password"
            required
            minLength={8}
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="At least 8 characters"
          />
        </div>
        <div className="space-y-1.5">
          <label htmlFor="reg-locale" className="text-xs font-semibold text-muted-foreground">
            Preferred language / भाषा
          </label>
          <Select id="reg-locale" value={locale} onChange={(e) => setLocaleValue(e.target.value)}>
            <option value="en">English</option>
            <option value="hi">हिंदी (Hindi)</option>
          </Select>
        </div>
        <Button type="submit" className="w-full" disabled={loading} data-testid="register-submit">
          {loading ? 'Creating account…' : 'Create account'}
        </Button>
      </form>
    </AuthLayout>
  );
}

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [debugToken, setDebugToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setMessage(null);
    setError(null);
    setDebugToken(null);
    try {
      const res = await api<{ message: string; debug_token: string | null }>('/api/auth/forgot-password', {
        method: 'POST',
        body: JSON.stringify({ email }),
      });
      setMessage(res.message);
      setDebugToken(res.debug_token);
    } catch (err: any) {
      setError(err?.message || 'Request failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthLayout
      title="Reset password"
      subtitle="Enter your email to generate a password reset token."
      footer={
        <Link to="/login" className="text-accent hover:underline">
          Back to sign in
        </Link>
      }
    >
      <form onSubmit={onSubmit} className="space-y-4">
        {message && <p className="text-sm text-muted-foreground">{message}</p>}
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" />
        <Button type="submit" className="w-full" disabled={loading}>
          {loading ? 'Requesting…' : 'Generate reset token'}
        </Button>
        {debugToken && (
          <div className="rounded-md bg-accent-soft p-3 text-xs space-y-2">
            <p className="font-semibold text-accent">Development mode reset link:</p>
            <Link
              to={`/reset-password?token=${encodeURIComponent(debugToken)}`}
              className="block break-all text-accent underline"
            >
              Open reset page with token
            </Link>
            <p className="text-muted-foreground">In production, this token is sent by email only.</p>
          </div>
        )}
      </form>
    </AuthLayout>
  );
}

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const [token, setToken] = useState(params.get('token') || '');
  const [password, setPassword] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const res = await api<{ message: string }>('/api/auth/reset-password', {
        method: 'POST',
        body: JSON.stringify({ token, new_password: password }),
      });
      window.history.replaceState({}, '', '/reset-password');
      setMessage(res.message);
      setDone(true);
    } catch (err: any) {
      setError(err?.message || 'Reset failed');
    }
  };

  return (
    <AuthLayout
      title="Choose a new password"
      subtitle="Use at least 8 characters."
      footer={
        <Link to="/login" className="text-accent hover:underline">
          Back to sign in
        </Link>
      }
    >
      {done ? (
        <p className="text-sm text-accent">{message}</p>
      ) : (
        <form onSubmit={onSubmit} className="space-y-4">
          {error && <p className="text-sm text-danger">{error}</p>}
          <div className="space-y-1.5">
            <label htmlFor="reset-token" className="text-xs font-semibold text-muted-foreground">
              Reset token
            </label>
            <Input id="reset-token" required value={token} onChange={(e) => setToken(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="reset-password" className="text-xs font-semibold text-muted-foreground">
              New password
            </label>
            <Input
              id="reset-password"
              type="password"
              minLength={8}
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <Button type="submit" className="w-full">
            Reset password
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
