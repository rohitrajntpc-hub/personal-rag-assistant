import React, { useEffect, useState } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeftRight,
  Bot,
  Brain,
  ChevronLeft,
  ChevronRight,
  FileText,
  FlaskConical,
  GraduationCap,
  Library,
  LogOut,
  Menu,
  Mic,
  Moon,
  Network,
  Plus,
  Search,
  Settings,
  Sun,
  SunMedium,
  X,
} from 'lucide-react';
import { api } from '@/api/client';
import { useAuthStore } from '@/stores/authStore';
import { useUIStore } from '@/stores/uiStore';
import { formatDate, t } from '@/lib/utils';
import type { ConversationItem } from '@/lib/types';
import { Avatar } from '@/components/ui/avatar';

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

export function AppShell({ children }: { children: React.ReactNode }) {
  const navigate = useNavigate();
  const user = useAuthStore((s) => s.user);
  const refreshToken = useAuthStore((s) => s.refreshToken);
  const clearAuth = useAuthStore((s) => s.clearAuth);
  const locale = useUIStore((s) => s.locale);
  const theme = useUIStore((s) => s.theme);
  const toggleTheme = useUIStore((s) => s.toggleTheme);
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const conversations = useQuery({
    queryKey: ['conversations', 'sidebar'],
    enabled: Boolean(user),
    queryFn: () => api<ConversationItem[]>('/api/conversations'),
  });

  const startNewChat = () => {
    navigate('/chat');
    setMobileOpen(false);
  };

  const handleLogout = async () => {
    try {
      if (refreshToken) await api('/api/auth/logout', { method: 'POST', body: JSON.stringify({ refresh_token: refreshToken }) });
    } catch {
      // proceed locally regardless
    }
    clearAuth();
    navigate('/login');
  };

  const navItems = [
    { to: '/search', icon: Search, label: t(locale, 'Search', 'खोजें'), testId: 'nav-search' },
    { to: '/library', icon: Library, label: t(locale, 'Library', 'लाइब्रेरी'), testId: 'nav-library' },
    { to: '/memory', icon: Brain, label: t(locale, 'Memory', 'मेमोरी'), testId: 'nav-memory' },
    { to: '/graph', icon: Network, label: t(locale, 'Knowledge Graph', 'नॉलेज ग्राफ'), testId: 'nav-graph' },
    { to: '/compare', icon: ArrowLeftRight, label: t(locale, 'Document Compare', 'दस्तावेज़ तुलना'), testId: 'nav-compare' },
    { to: '/research', icon: FlaskConical, label: t(locale, 'Research Agent', 'रिसर्च एजेंट'), testId: 'nav-research' },
    { to: '/resume', icon: FileText, label: t(locale, 'Resume Builder', 'रिज़्यूमे बिल्डर'), testId: 'nav-resume' },
    { to: '/study', icon: GraduationCap, label: t(locale, 'Study Mode', 'स्टडी मोड'), testId: 'nav-study' },
    { to: '/briefing', icon: SunMedium, label: t(locale, 'Daily Briefing', 'डेली ब्रीफिंग'), testId: 'nav-briefing' },
    { to: '/voice', icon: Mic, label: t(locale, 'Voice Assistant', 'वॉइस असिस्टेंट'), testId: 'nav-voice' },
    { to: '/agents', icon: Bot, label: t(locale, 'Agents', 'एजेंट'), testId: 'nav-agents' },
    { to: '/settings', icon: Settings, label: t(locale, 'Settings', 'सेटिंग्स'), testId: 'nav-settings' },
  ];

  const sidebarContent = (
    <div className="flex h-full flex-col">
      <div className="flex h-14 items-center justify-between px-4">
        <Link to="/" className="text-base font-semibold text-accent truncate" onClick={() => setMobileOpen(false)}>
          {t(locale, 'AI Assistant', 'AI सहायक')}
        </Link>
        <button
          type="button"
          onClick={() => {
            if (window.innerWidth < 1024) setMobileOpen(false);
            else setCollapsed((v) => !v);
          }}
          className="rounded-md p-2 text-muted-foreground hover:bg-muted"
          aria-label="Toggle sidebar"
        >
          {mobileOpen ? <X size={16} /> : collapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
        </button>
      </div>

      <div className="px-3 pb-3">
        <button
          type="button"
          data-testid="new-chat-button"
          onClick={startNewChat}
          className="flex w-full items-center gap-2 rounded-md bg-accent px-3 py-2 text-sm font-semibold text-white hover:bg-accent/90"
        >
          <Plus size={16} />
          {!collapsed && <span>{t(locale, 'New chat', 'नई चैट')}</span>}
        </button>
      </div>

      <nav className="space-y-0.5 px-2">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              data-testid={item.testId}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-md px-3 py-2 text-sm ${
                  isActive ? 'bg-accent-soft font-semibold text-accent' : 'text-foreground hover:bg-muted'
                }`
              }
            >
              <Icon size={16} className="shrink-0" />
              {!collapsed && <span className="truncate">{item.label}</span>}
            </NavLink>
          );
        })}
      </nav>

      <div className="mt-4 flex-1 overflow-y-auto px-2 pb-3">
        {!collapsed && (
          <p className="px-3 pb-2 text-xs font-medium text-muted-foreground">
            {t(locale, 'Recent chats', 'हाल की चैट')}
          </p>
        )}
        <div className="space-y-0.5">
          {!collapsed && (conversations.data || []).length === 0 && (
            <p className="px-3 py-1 text-xs text-muted-foreground">
              {t(locale, 'No conversations yet.', 'अभी कोई चैट नहीं।')}
            </p>
          )}
          {(conversations.data || []).slice(0, 20).map((c) => (
            <NavLink
              key={c.id}
              to={`/chat/${c.id}`}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) =>
                `block rounded-md px-3 py-2 text-sm ${
                  isActive ? 'bg-muted font-medium text-foreground' : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                }`
              }
              title={c.title}
            >
              {!collapsed ? (
                <div className="truncate">{c.title || t(locale, 'Untitled chat', 'बिना नाम चैट')}</div>
              ) : (
                <div className="truncate text-center">•</div>
              )}
            </NavLink>
          ))}
        </div>
      </div>

      <div className="border-t border-border p-3">
        <div className={`flex items-center ${collapsed ? 'justify-center' : 'gap-3'}`}>
          <Avatar name={user?.profile?.display_name || user?.email} />
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-foreground">
                {user?.profile?.display_name || user?.email}
              </p>
              <p className="truncate text-xs text-muted-foreground">{user?.email}</p>
            </div>
          )}
        </div>
        {!collapsed && (
          <button
            type="button"
            onClick={handleLogout}
            className="mt-3 flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <LogOut size={15} />
            {t(locale, 'Sign out', 'साइन आउट')}
          </button>
        )}
      </div>
    </div>
  );

  const width = collapsed ? 'w-[72px]' : 'w-[280px]';

  return (
    <div className="min-h-screen bg-background text-foreground">
      <div className="flex min-h-screen">
        <aside className={`hidden border-r border-border bg-surface lg:block ${width}`}>{sidebarContent}</aside>

        {mobileOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden">
            <div className="fixed inset-0 bg-black/30" onClick={() => setMobileOpen(false)} />
            <aside className="relative z-50 h-full w-[280px] border-r border-border bg-surface shadow-soft">{sidebarContent}</aside>
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-border bg-background/95 px-4 backdrop-blur">
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="rounded-md p-2 text-muted-foreground hover:bg-muted lg:hidden"
                onClick={() => setMobileOpen(true)}
                aria-label="Open menu"
              >
                <Menu size={18} />
              </button>
              <span className="hidden text-sm text-muted-foreground sm:inline">
                {t(locale, 'Your private knowledge workspace', 'आपका निजी ज्ञान कार्यक्षेत्र')}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                data-testid="theme-toggle"
                onClick={toggleTheme}
                className="rounded-md p-2 text-muted-foreground hover:bg-muted"
                aria-label="Toggle theme"
                title={theme === 'dark' ? 'Light mode' : 'Dark mode'}
              >
                {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
              </button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    data-testid="user-menu-trigger"
                    className="rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
                    aria-label="Account menu"
                  >
                    <Avatar name={user?.profile?.display_name || user?.email} className="h-8 w-8" />
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" side="bottom">
                  <DropdownMenuItem onClick={() => navigate('/settings')}>Profile &amp; settings</DropdownMenuItem>
                  <DropdownMenuItem onClick={() => navigate('/stats')}>Usage statistics</DropdownMenuItem>
                  <DropdownMenuItem onClick={handleLogout}>
                    <LogOut className="h-4 w-4" /> {t(locale, 'Log out', 'लॉग आउट')}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </header>

          <main className="min-w-0 flex-1">{children}</main>
        </div>
      </div>
    </div>
  );
}
