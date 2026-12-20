'use client';

import ProfileManagementDialog from '@/app/components/shared/profile-management-dialog';
import { LazyIcon } from '@/app/components/ui/LazyIcon';
import { Toaster } from '@/app/components/ui/sonner';
import { useAuth } from '@/app/context/AuthContext';
import { openCallSimulationRealtimeStream } from '@/app/lib/assessment/call-simulation-client';
import { getRoleHomePath, navigateToPath } from '@/app/utils/auth-navigation';
import {
    applyUserSettingsToDocument,
    buildDefaultUserSettings,
    broadcastUserSettings,
    cacheUserSettings,
    loadUserSettings,
    readCachedUserSettings,
    saveUserSettings,
    USER_SETTINGS_EVENT,
    type UserDashboardSettings,
} from '@/app/utils/user-settings';
import Image from 'next/image';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';

interface SidebarItem {
  label: string;
  icon: ReactNode;
  href: string;
  badge?: number;
  section?: string;
}

const ROLE_LABEL_MAP = {
  trainee: 'Trainee Workspace',
  trainer: 'Trainer Workspace',
  admin: 'Admin Console',
} as const;

const SIDEBAR_BADGE_CACHE_TTL_MS = 30_000;
const sidebarBadgeCache = new Map<string, { expiresAt: number; badges: Record<string, number> }>();
const sidebarBadgeRequests = new Map<string, Promise<Record<string, number> | null>>();

const formatPathLabel = (value: string) =>
  value
    .replace(/\?.*$/, '')
    .replace(/^\[|\]$/g, '')
    .replace(/[-_]+/g, ' ')
    .replace(/\b\w/g, (character) => character.toUpperCase());

export function DashboardLayout({
  children,
  sidebarItems,
  userRole = 'trainee',
}: {
  children: React.ReactNode;
  sidebarItems: SidebarItem[];
  userRole?: string;
}) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // Removed navSearch and setNavSearch for navigation search removal
  const [dashboardSettings, setDashboardSettings] = useState<UserDashboardSettings>(
    () => readCachedUserSettings() ?? buildDefaultUserSettings(),
  );
  const [sidebarBadgeMap, setSidebarBadgeMap] = useState<Record<string, number>>({});
  const settingsEditRef = useRef(0);
  const { user, token, isLoading } = useAuth();
  const pathname = usePathname();
  const resolvedUserRole = userRole === 'admin' || userRole === 'trainer' || userRole === 'trainee'
    ? userRole
    : 'trainee';
  const isTopNavigation = dashboardSettings.topNavigation;
  const isMinifiedSidebar = dashboardSettings.minifyNavigation && !isTopNavigation;
  const isHiddenSidebar = dashboardSettings.hideNavigation && !isTopNavigation;
  const desktopMenuEnabled = isHiddenSidebar;
  const roleHomePath = getRoleHomePath(resolvedUserRole);
  const contentWidthClass = dashboardSettings.boxedLayout ? 'max-w-[1380px] 2xl:max-w-[1460px]' : 'max-w-none';
  const contentOuterSpacingClass = dashboardSettings.boxedLayout
    ? 'px-2 py-1.5 sm:px-3 sm:py-2 lg:px-3 lg:py-2 xl:px-4 xl:py-2'
    : 'px-2 py-1.5 sm:px-3 sm:py-2 lg:px-3 lg:py-2 xl:px-4 xl:py-2';
  const contentInnerSpacingClass = dashboardSettings.boxedLayout ? 'p-2 sm:p-2.5 lg:p-3 xl:p-3' : 'p-2 sm:p-2.5 lg:p-3 xl:p-3';

  // Page scrolls as a document; the desktop sidebar pins to the viewport.
  let desktopSidebarStateClass = 'lg:translate-x-0 lg:sticky lg:top-0 lg:bottom-auto lg:h-dvh lg:self-start';
  if (isTopNavigation) {
    desktopSidebarStateClass = 'lg:hidden';
  } else if (isHiddenSidebar) {
    desktopSidebarStateClass = sidebarOpen ? 'lg:translate-x-0 lg:fixed' : 'lg:-translate-x-full lg:fixed';
  }

  useEffect(() => {
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setSidebarOpen(false);
      }
    };

    window.addEventListener('keydown', handleEscape);
    return () => window.removeEventListener('keydown', handleEscape);
  }, []);

  useEffect(() => {
    if (
      typeof window !== 'undefined' &&
      (window.innerWidth < 1024 || dashboardSettings.hideNavigation || dashboardSettings.topNavigation)
    ) {
      setSidebarOpen(false);
    }
  }, [dashboardSettings.hideNavigation, dashboardSettings.topNavigation, pathname]);

  useEffect(() => {
    applyUserSettingsToDocument(dashboardSettings);
  }, [dashboardSettings]);

  useEffect(() => {
    const cachedSettings = readCachedUserSettings();
    if (cachedSettings) {
      setDashboardSettings(cachedSettings);
      applyUserSettingsToDocument(cachedSettings);
    }

    let isMounted = true;
    const handleSettingsUpdate = (event: Event) => {
      const nextSettings = (event as CustomEvent<UserDashboardSettings>).detail;
      if (nextSettings) {
        setDashboardSettings(nextSettings);
      }
    };

    window.addEventListener(USER_SETTINGS_EVENT, handleSettingsUpdate as EventListener);

    void loadUserSettings()
      .then((loadedSettings) => {
        if (isMounted) {
          setDashboardSettings(loadedSettings);
        }
      })
      .catch(() => {
        // Keep cached or default settings when the database read is unavailable.
      });

    return () => {
      isMounted = false;
      window.removeEventListener(USER_SETTINGS_EVENT, handleSettingsUpdate as EventListener);
    };
  }, []);

  useEffect(() => {
    if (isLoading) {
      return;
    }

    if (!user) {
      navigateToPath('/login');
      return;
    }

    if (user.user_role !== resolvedUserRole) {
      navigateToPath(getRoleHomePath(user.user_role));
    }
  }, [isLoading, resolvedUserRole, user]);

  // Avoid eager prefetching of all sidebar routes; Next.js already prefetches visible links when appropriate.

  useEffect(() => {
    if (resolvedUserRole !== 'trainee' || !token) {
      setSidebarBadgeMap({});
      return;
    }

    let isMounted = true;
    const badgeCacheKey = `trainee:${token}`;

    const loadSidebarBadges = async () => {
      const cached = sidebarBadgeCache.get(badgeCacheKey);
      if (cached && cached.expiresAt > Date.now()) {
        if (isMounted) {
          setSidebarBadgeMap(cached.badges);
        }
        return;
      }

      const inFlightRequest = sidebarBadgeRequests.get(badgeCacheKey);
      if (inFlightRequest) {
        const badges = await inFlightRequest;
        if (isMounted && badges) {
          setSidebarBadgeMap(badges);
        }
        return;
      }

      const request = (async () => {
        try {
          const response = await fetch('/api/notifications?limit=20', {
            headers: {
              Authorization: `Bearer ${token}`,
            },
            cache: 'no-store',
          });
          if (!response.ok) {
            return null;
          }
          const payload = (await response.json().catch(() => null)) as
            | { notifications?: Array<{ href?: string | null }> }
            | null;
          const notifications = payload?.notifications || [];
          const certificateBadge = notifications.filter((item) => {
            const href = item.href || '';
            return href.startsWith('/trainee/certificates') || href.startsWith('/trainee/reports?tab=certificates');
          }).length;
          const callSimulationBadge = notifications.filter((item) => (item.href || '').startsWith('/trainee/call-simulation')).length;
          const badges = {
            '/trainee/certificates': certificateBadge,
            '/trainee/call-simulation': callSimulationBadge,
          };
          sidebarBadgeCache.set(badgeCacheKey, {
            expiresAt: Date.now() + SIDEBAR_BADGE_CACHE_TTL_MS,
            badges,
          });
          return badges;
        } catch {
          // Keep the rest of the workspace responsive when notifications are temporarily unavailable.
          return null;
        } finally {
          sidebarBadgeRequests.delete(badgeCacheKey);
        }
      })();

      sidebarBadgeRequests.set(badgeCacheKey, request);

      try {
        if (!isMounted) {
          return;
        }
        const badges = await request;
        if (isMounted && badges) {
          setSidebarBadgeMap(badges);
        }
      } catch {
        // Keep the rest of the workspace responsive when notifications are temporarily unavailable.
      }
    };

    void loadSidebarBadges();
    const intervalId = window.setInterval(() => {
      void loadSidebarBadges();
    }, 60000);

    let stream: EventSource | null = null;
    try {
      stream = openCallSimulationRealtimeStream();
      stream.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data) as { type?: string };
          if (payload.type === 'session_changed' || payload.type === 'certificate_changed') {
            void loadSidebarBadges();
          }
        } catch {
          // Ignore malformed realtime payloads.
        }
      };
    } catch {
      // Realtime badges are optional; polling keeps this functional.
    }

    return () => {
      isMounted = false;
      window.clearInterval(intervalId);
      stream?.close();
    };
  }, [resolvedUserRole, token]);

  const resolvedSidebarItems = sidebarItems.map((item) => ({
    ...item,
    badge: sidebarBadgeMap[item.href] ?? item.badge,
  }));
  // No search: all items shown
  const groupedSidebarItems = useMemo(() => {
    const groups = new Map<string, typeof resolvedSidebarItems>();
    resolvedSidebarItems.forEach((item) => {
      const section = item.section || 'Workspace';
      const items = groups.get(section);
      if (items) {
        items.push(item);
      } else {
        groups.set(section, [item]);
      }
    });
    return Array.from(groups.entries()).map(([section, items]) => ({ section, items }));
  }, [resolvedSidebarItems]);
  const isActivePath = useMemo(
    () => (href: string) => pathname === href || pathname.startsWith(`${href}/`),
    [pathname],
  );
  const activeSidebarItem = useMemo(() => {
    return [...resolvedSidebarItems]
      .sort((left, right) => right.href.length - left.href.length)
      .find((item) => isActivePath(item.href));
  }, [isActivePath, resolvedSidebarItems]);

  const inferredPageLabel = useMemo(() => {
    const segments = pathname.split('/').filter(Boolean);
    const lastSegment = segments.at(-1);
    return lastSegment ? formatPathLabel(lastSegment) : 'Workspace';
  }, [pathname]);
  const currentPageLabel = activeSidebarItem?.label || inferredPageLabel;
  const currentPageSection = activeSidebarItem?.section || ROLE_LABEL_MAP[resolvedUserRole];
  const headerBreadcrumbs = useMemo(() => {
    const items: Array<{ label: string; href?: string }> = [
      { label: ROLE_LABEL_MAP[resolvedUserRole], href: roleHomePath },
    ];

    if (currentPageSection && currentPageSection !== ROLE_LABEL_MAP[resolvedUserRole]) {
      items.push({ label: currentPageSection });
    }

    if (!activeSidebarItem) {
      const rolePrefix = `/${resolvedUserRole}/`;
      const pathAfterRole = pathname.startsWith(rolePrefix)
        ? pathname.slice(rolePrefix.length)
        : pathname.replace(/^\//, '');
      const routeSegments = pathAfterRole.split('/').filter(Boolean);

      routeSegments.slice(0, -1).forEach((segment, index) => {
        const href = `/${resolvedUserRole}/${routeSegments.slice(0, index + 1).join('/')}`;
        items.push({ label: formatPathLabel(segment), href });
      });
    }

    if (currentPageLabel && currentPageLabel !== currentPageSection) {
      items.push({ label: currentPageLabel });
    }

    return items;
  }, [activeSidebarItem, currentPageLabel, currentPageSection, pathname, resolvedUserRole, roleHomePath]);

  const isDarkTheme =
    dashboardSettings.themeMode === 'dark' ||
    (dashboardSettings.themeMode === 'default' &&
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-color-scheme: dark)').matches);

  // Apply immediately, then persist; roll back if the save fails.
  const updateDashboardSettings = (patch: Partial<UserDashboardSettings>) => {
    const previous = dashboardSettings;
    const next = { ...previous, ...patch };
    const editId = ++settingsEditRef.current;
    setDashboardSettings(next);
    cacheUserSettings(next);
    broadcastUserSettings(next);
    saveUserSettings(next).catch(() => {
      if (editId !== settingsEditRef.current) return;
      setDashboardSettings(previous);
      cacheUserSettings(previous);
      broadcastUserSettings(previous);
      toast.error('Could not save your preference. Try again.');
    });
  };

  const handleSidebarLinkClick = () => {
    if (typeof window !== 'undefined' && (window.innerWidth < 1024 || isHiddenSidebar)) {
      setSidebarOpen(false);
    }
  };

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background text-foreground px-4 py-6">
        <div className="text-sm text-muted-foreground">Loading dashboard...</div>
      </div>
    );
  }

  if (!user || user.user_role !== resolvedUserRole) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background text-foreground px-4 py-6">
        <div className="text-sm text-muted-foreground">Redirecting to your workspace...</div>
      </div>
    );
  }

  return (
    <div className="relative flex min-h-dvh overflow-x-clip bg-background text-foreground">
      <a href="#workspace-main-content" className="skip-to-content">
        Skip to main content
      </a>
      <div
        className="absolute inset-0"
        style={{
          backgroundImage:
            'linear-gradient(180deg, var(--card) 0%, var(--background) 36%, var(--muted) 100%)',
        }}
      />
      <Toaster position="top-right" richColors theme={isDarkTheme ? 'dark' : 'light'} />
      {sidebarOpen && (
        <button
          type="button"
          aria-label="Close navigation menu"
          onClick={() => setSidebarOpen(false)}
          className={`fixed inset-0 z-40 bg-slate-950/55 backdrop-blur-[1px] ${isHiddenSidebar ? '' : 'lg:hidden'}`}
        />
      )}

      {/* Sidebar */}
      <aside
        id="dashboard-sidebar"
        aria-label={`${ROLE_LABEL_MAP[resolvedUserRole]} navigation`}
        className={`fixed inset-y-0 left-0 z-50 w-[16.5rem] max-w-[86vw] border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[transform,visibility] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${isMinifiedSidebar ? 'lg:w-[4.5rem]' : 'lg:w-[16.5rem]'} lg:max-w-none ${desktopSidebarStateClass} ${
          sidebarOpen ? 'translate-x-0' : `-translate-x-full max-lg:invisible ${isHiddenSidebar ? 'lg:invisible' : ''}`
        }`}
      >
        <div className="flex h-full flex-col">
          <div className={`flex items-center gap-3 border-b border-sidebar-border px-4 py-4 ${isMinifiedSidebar ? 'lg:justify-center lg:px-0' : ''}`}>
            <div className="relative size-10 shrink-0 overflow-hidden rounded-full bg-white/10">
              <Image
                src="/spvlogo.png"
                alt="St. Peter Velle Technical Training Center logo"
                fill
                priority
                sizes="40px"
                className="object-cover"
              />
            </div>
            <div className={`min-w-0 ${isMinifiedSidebar ? 'lg:hidden' : ''}`}>
              <p className="line-clamp-2 text-sm font-medium leading-5 text-white">
                Speech-Enabled Microlearning Platform
              </p>
              <p className="text-xs leading-4 text-sidebar-foreground/60">
                {ROLE_LABEL_MAP[resolvedUserRole]}
                {process.env.NEXT_PUBLIC_DEMO_MODE === '1' ? (
                  <span className="ml-2 rounded-md border border-white/20 px-1.5 py-px text-[11px] font-medium text-white">Demo</span>
                ) : null}
              </p>
            </div>
          </div>

          <nav className="flex-1 overflow-y-auto px-3 py-4" aria-label={`${resolvedUserRole} workspace navigation`}>
            {groupedSidebarItems.map((group) => (
              <div key={group.section} className="mt-6 first:mt-0">
                <p className={`mb-2 px-3 text-xs font-medium text-sidebar-foreground/55 ${isMinifiedSidebar ? 'lg:sr-only' : ''}`}>
                  {group.section}
                </p>
                <ul className="space-y-1">
                  {group.items.map((item) => {
                    const isActive = isActivePath(item.href);
                    return (
                      <li key={item.href}>
                        <Link
                          href={item.href}
                          prefetch={true}
                          onClick={handleSidebarLinkClick}
                          title={isMinifiedSidebar ? item.label : undefined}
                          aria-current={isActive ? 'page' : undefined}
                          className={`relative flex h-10 items-center gap-3 rounded-lg px-3 text-sm font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40 ${
                            isMinifiedSidebar ? 'lg:justify-center lg:px-0' : ''
                          } ${
                            isActive
                              ? 'bg-white/10 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                              : 'text-sidebar-foreground/75 hover:bg-white/5 hover:text-white'
                          }`}
                        >
                          <span className="flex size-5 shrink-0 items-center justify-center [&_svg]:size-[18px] [&_svg]:stroke-[1.75]">
                            {item.icon}
                          </span>
                          <span className={`min-w-0 flex-1 truncate ${isMinifiedSidebar ? 'lg:sr-only' : ''}`}>{item.label}</span>
                          {item.badge ? (
                            <span
                              className={`rounded-md bg-red-500/90 px-1.5 text-xs leading-5 font-medium tabular-nums text-white ${
                                isMinifiedSidebar ? 'lg:absolute lg:right-2 lg:top-1 lg:px-1 lg:text-[0.625rem] lg:leading-4' : ''
                              }`}
                            >
                              {item.badge}
                            </span>
                          ) : null}
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
          </nav>

          <div className={`flex items-center gap-1 border-t border-sidebar-border p-3 ${isMinifiedSidebar ? 'lg:flex-col' : ''}`}>
            <button
              type="button"
              onClick={() => updateDashboardSettings({ themeMode: isDarkTheme ? 'light' : 'dark' })}
              aria-label={isDarkTheme ? 'Switch to light theme' : 'Switch to dark theme'}
              title={isMinifiedSidebar ? (isDarkTheme ? 'Light theme' : 'Dark theme') : undefined}
              className={`flex h-9 min-w-0 flex-1 items-center gap-3 rounded-lg px-3 text-sm text-sidebar-foreground/75 transition-colors duration-150 hover:bg-white/5 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40 ${
                isMinifiedSidebar ? 'lg:w-10 lg:flex-none lg:justify-center lg:px-0' : ''
              }`}
            >
              <LazyIcon name={isDarkTheme ? 'Sun' : 'Moon'} size={18} strokeWidth={1.75} />
              <span className={`truncate ${isMinifiedSidebar ? 'lg:sr-only' : ''}`}>{isDarkTheme ? 'Light theme' : 'Dark theme'}</span>
            </button>
            {!isTopNavigation && !isHiddenSidebar ? (
              <button
                type="button"
                onClick={() => updateDashboardSettings({ minifyNavigation: !isMinifiedSidebar })}
                aria-controls="dashboard-sidebar"
                aria-expanded={!isMinifiedSidebar}
                aria-label={isMinifiedSidebar ? 'Expand sidebar' : 'Collapse sidebar'}
                title={isMinifiedSidebar ? 'Expand sidebar' : 'Collapse sidebar'}
                className="hidden size-9 shrink-0 items-center justify-center rounded-lg text-sidebar-foreground/75 transition-colors duration-150 hover:bg-white/5 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40 lg:flex"
              >
                <LazyIcon name={isMinifiedSidebar ? 'PanelLeftOpen' : 'PanelLeftClose'} size={18} strokeWidth={1.75} />
              </button>
            ) : null}
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="relative z-10 flex min-w-0 flex-1 flex-col">
        <header
          role="banner"
          className={`workspace-topbar flex items-center gap-3 border-b border-border/80 px-4 py-3 lg:px-6 ${
            dashboardSettings.fixedHeader ? 'sticky top-0 z-30' : ''
          }`}
        >
          <button
            type="button"
            onClick={() => setSidebarOpen((prev) => !prev)}
            aria-controls="dashboard-sidebar"
            aria-expanded={sidebarOpen}
            className={`inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-background text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground ${
              desktopMenuEnabled ? 'lg:inline-flex' : 'lg:hidden'
            }`}
            aria-label={sidebarOpen ? 'Close navigation menu' : 'Open navigation menu'}
          >
            <LazyIcon name={sidebarOpen ? 'X' : 'Menu'} size={18} strokeWidth={1.75} />
          </button>

          <div className="min-w-0 flex-1">
            <div className="workspace-breadcrumbs">
              {headerBreadcrumbs.map((item, index) => (
                <div key={`${item.label}-${index}`} className="contents">
                  {index > 0 ? (
                    <span className="workspace-breadcrumb-separator">
                      <LazyIcon name="ChevronRight" size={14} />
                    </span>
                  ) : null}
                  {item.href ? (
                    <Link href={item.href} className="transition-colors hover:text-foreground">
                      {item.label}
                    </Link>
                  ) : (
                    <span>{item.label}</span>
                  )}
                </div>
              ))}
            </div>
            <h1 className="truncate text-xl font-semibold leading-7 text-foreground sm:text-2xl sm:leading-8">
              {currentPageLabel}
            </h1>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {isTopNavigation ? (
              <button
                type="button"
                onClick={() => updateDashboardSettings({ themeMode: isDarkTheme ? 'light' : 'dark' })}
                aria-label={isDarkTheme ? 'Switch to light theme' : 'Switch to dark theme'}
                className="hidden size-10 items-center justify-center rounded-lg border border-border bg-background text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground lg:inline-flex"
              >
                <LazyIcon name={isDarkTheme ? 'Sun' : 'Moon'} size={18} strokeWidth={1.75} />
              </button>
            ) : null}
            <ProfileManagementDialog />
          </div>
        </header>

        {isTopNavigation ? (
          <div className="hidden border-b border-border bg-background/88 backdrop-blur lg:block">
            <div className={`mx-auto w-full px-4 py-3 sm:px-5 lg:px-6 ${contentWidthClass}`}>
              <nav aria-label={`${resolvedUserRole} workspace sections`} className="dashboard-balanced-grid">
                {groupedSidebarItems.map((group) => (
                  <div
                    key={`top-group-${group.section}`}
                    className="rounded-xl border border-border/70 bg-card/90 px-3 py-2.5 shadow-[0_16px_34px_-30px_rgba(15,23,42,0.26)]"
                  >
                    <div className="mb-2.5 flex items-center gap-2">
                      <div className="text-[0.68rem] font-semibold uppercase tracking-normal text-muted-foreground">
                        {group.section}
                      </div>
                      <div className="h-px flex-1 bg-border/80" />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {group.items.map((item) => (
                          <Link
                          key={`top-${item.href}`}
                          href={item.href}
                          aria-current={isActivePath(item.href) ? 'page' : undefined}
                          className={`inline-flex min-h-9 items-center gap-2 rounded-full border px-2.5 py-1.5 text-[0.84rem] font-medium transition-[background-color,color,border-color,box-shadow] ${
                            isActivePath(item.href)
                              ? 'border-primary/16 bg-primary text-primary-foreground shadow-[0_14px_28px_-20px_rgba(29,86,216,0.45)]'
                              : 'border-border/80 bg-background text-muted-foreground hover:border-primary/18 hover:bg-secondary hover:text-foreground'
                          }`}
                        >
                          <span>{item.icon}</span>
                          <span>{item.label}</span>
                          {item.badge ? (
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                isActivePath(item.href)
                                  ? 'bg-white/18 text-white'
                                  : 'bg-red-100 text-red-800'
                              }`}
                            >
                              {item.badge}
                            </span>
                          ) : null}
                        </Link>
                      ))}
                    </div>
                  </div>
                ))}
              </nav>
            </div>
          </div>
        ) : null}

        {/* Page Content */}
        <main
          id="workspace-main-content"
          role="main"
          className="min-w-0 flex-1"
          tabIndex={-1}
        >
          <div className={`dashboard-page mx-auto w-full ${contentOuterSpacingClass} ${contentWidthClass}`}>
            <div
              className={`workspace-shell rounded-[1.35rem] text-card-foreground ${contentInnerSpacingClass}`}
            >
              {children}
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
