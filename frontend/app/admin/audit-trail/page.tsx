'use client';

import {
    Bar,
    BarChart,
    CartesianGrid,
    Cell,
    Line,
    LineChart,
    Pie,
    PieChart,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from '@/app/components/ui/chart.recharts';
import { LazyIcon } from '@/app/components/ui/LazyIcon';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

const Activity = (props: any) => <LazyIcon name="Activity" {...props} />;
const AlertTriangle = (props: any) => <LazyIcon name="AlertTriangle" {...props} />;
const Download = (props: any) => <LazyIcon name="Download" {...props} />;
const Eye = (props: any) => <LazyIcon name="Eye" {...props} />;
const FileSpreadsheet = (props: any) => <LazyIcon name="FileSpreadsheet" {...props} />;
const FileText = (props: any) => <LazyIcon name="FileText" {...props} />;
const Printer = (props: any) => <LazyIcon name="Printer" {...props} />;
const Loader2 = (props: any) => <LazyIcon name="Loader2" {...props} />;
const RefreshCw = (props: any) => <LazyIcon name="RefreshCw" {...props} />;
const Search = (props: any) => <LazyIcon name="Search" {...props} />;
const ShieldCheck = (props: any) => <LazyIcon name="ShieldCheck" {...props} />;
const UserCheck = (props: any) => <LazyIcon name="UserCheck" {...props} />;

import { adminSidebarItems } from '@/app/admin/nav';
import { DashboardLayout } from '@/app/components/DashboardLayout';
import { Badge } from '@/app/components/ui/badge';
import { Button } from '@/app/components/ui/button';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from '@/app/components/ui/dialog';
import { apiFetch, downloadApiFile } from '@/app/utils/api';

type AuditLog = {
  id: string;
  user_id?: string | null;
  user_name?: string | null;
  user_email?: string | null;
  role?: string | null;
  action_type: string;
  module_name?: string | null;
  entity_type?: string | null;
  entity_id?: string | null;
  description?: string | null;
  old_data?: Record<string, unknown>;
  new_data?: Record<string, unknown>;
  changed_fields?: string[];
  status: string;
  severity: string;
  ip_address?: string | null;
  browser_info?: string | null;
  device_type?: string | null;
  batch_id?: string | null;
  trainee_id?: string | null;
  trainer_id?: string | null;
  session_id?: string | null;
  request_id?: string | null;
  endpoint?: string | null;
  http_method?: string | null;
  http_status?: number | null;
  metadata?: Record<string, unknown>;
  timestamp?: string | null;
};

type LogsResponse = {
  logs: AuditLog[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
};

type AuditSummary = {
  total_logs: number;
  logs_today: number;
  failed_actions: number;
  login_attempts: number;
  active_users_today: number;
  recent_critical: AuditLog[];
  activity_by_module: Array<{ module: string; count: number }>;
  activity_by_role: Array<{ role: string; count: number }>;
  most_active_users: Array<{ user: string; email?: string | null; count: number }>;
  activity_trend: Array<{ date: string; count: number }>;
  login_trend: Array<{ date: string; count: number }>;
  activity_totals: Record<string, number>;
};

type FilterOptions = {
  roles: string[];
  modules: string[];
  actions: string[];
  severities: string[];
  statuses: string[];
  endpoints: string[];
};

type AuditFilters = {
  search: string;
  role: string;
  module: string;
  action_type: string;
  severity: string;
  status: string;
  endpoint: string;
  request_id: string;
  start_date: string;
  end_date: string;
  hide_views: boolean;
  sort: 'newest' | 'oldest';
  page: number;
  page_size: number;
};

const DEFAULT_FILTERS: AuditFilters = {
  search: '',
  role: '',
  module: '',
  action_type: '',
  severity: '',
  status: '',
  endpoint: '',
  request_id: '',
  start_date: '',
  end_date: '',
  hide_views: true,
  sort: 'newest',
  page: 1,
  page_size: 25,
};

// Filters that narrow the result set; sort and paging only reorder or slice it.
const NARROWING_FILTER_KEYS = [
  'search', 'role', 'module', 'action_type', 'severity', 'status', 'endpoint', 'request_id', 'start_date', 'end_date', 'hide_views',
] as const satisfies readonly (keyof AuditFilters)[];
const FILTER_DEBOUNCE_MS = 300;
const filterControlClass = 'min-h-11 w-full rounded-xl border border-border bg-white px-3 text-sm text-foreground';

function FilterField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="grid gap-1 text-xs font-medium text-muted-foreground">
      <span>{label}</span>
      {children}
    </label>
  );
}

const CHART_COLORS = ['#1d56d8', '#11906f', '#c77c12', '#7c3aed', '#dc2626', '#0f766e'];

function labelize(value?: string | null) {
  if (!value) {
    return 'System';
  }
  return value
    .replace(/[_-]/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function formatDate(value?: string | null) {
  if (!value) {
    return 'Unavailable';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return 'Unavailable';
  }
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(parsed);
}

function compactDate(value: string) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' }).format(parsed);
}

function statusVariant(status: string) {
  if (status === 'success') {
    return 'success' as const;
  }
  if (status === 'failed') {
    return 'danger' as const;
  }
  return 'neutral' as const;
}

function severityVariant(severity: string) {
  if (severity === 'critical') {
    return 'danger' as const;
  }
  if (severity === 'warning') {
    return 'warning' as const;
  }
  return 'info' as const;
}

function buildQuery(filters: AuditFilters, includePagination = true) {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (!includePagination && ['page', 'page_size'].includes(key)) {
      return;
    }
    if (value !== '' && value !== undefined && value !== null) {
      params.set(key, String(value));
    }
  });
  return params.toString();
}

// The address bar keeps only filters that differ from the defaults, so a reload or shared link restores them.
function filtersToSearch(filters: AuditFilters) {
  const params = new URLSearchParams();
  (Object.keys(DEFAULT_FILTERS) as (keyof AuditFilters)[]).forEach((key) => {
    if (filters[key] !== DEFAULT_FILTERS[key]) {
      params.set(key, String(filters[key]));
    }
  });
  const query = params.toString();
  return query ? `?${query}` : '';
}

function filtersFromSearch(search: string): AuditFilters {
  const params = new URLSearchParams(search);
  const parsed: AuditFilters = { ...DEFAULT_FILTERS };
  (Object.keys(DEFAULT_FILTERS) as (keyof AuditFilters)[]).forEach((key) => {
    const raw = params.get(key);
    if (raw === null) {
      return;
    }
    const fallback = DEFAULT_FILTERS[key];
    if (typeof fallback === 'boolean') {
      (parsed[key] as boolean) = raw === 'true';
    } else if (typeof fallback === 'number') {
      const value = Number.parseInt(raw, 10);
      if (Number.isFinite(value) && value > 0) {
        (parsed[key] as number) = value;
      }
    } else if (key === 'sort') {
      parsed.sort = raw === 'oldest' ? 'oldest' : 'newest';
    } else {
      (parsed[key] as string) = raw;
    }
  });
  return parsed;
}

function JsonBlock({ value }: { value: unknown }) {
  const content = JSON.stringify(value ?? {}, null, 2);
  return (
    <pre className="max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 text-xs leading-5 text-slate-100">
      {content}
    </pre>
  );
}

function formatAuditValue(value: unknown) {
  if (value === undefined) {
    return '—';
  }
  if (value === null || value === '') {
    return 'Empty';
  }
  if (typeof value === 'object') {
    return JSON.stringify(value);
  }
  return String(value);
}

function buildChangeRows(log: AuditLog) {
  const before = log.old_data || {};
  const after = log.new_data || {};
  const fields = log.changed_fields?.length
    ? log.changed_fields
    : Array.from(new Set([...Object.keys(before), ...Object.keys(after)])).filter(
        (field) => JSON.stringify(before[field]) !== JSON.stringify(after[field]),
      );
  return fields.map((field) => ({ field, before: before[field], after: after[field] }));
}

function MetricTile({
  label,
  value,
  hint,
  icon,
}: {
  label: string;
  value: number | string;
  hint: string;
  icon: ReactNode;
}) {
  return (
    <div className="data-card p-5">
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-sm font-medium text-muted-foreground">{label}</p>
          <p className="mt-3 text-3xl font-bold tracking-normal text-foreground">{value}</p>
        </div>
        <div className="inline-flex size-11 items-center justify-center rounded-xl border border-primary/12 bg-primary/8 text-primary">
          {icon}
        </div>
      </div>
      <p className="mt-3 text-sm leading-6 text-muted-foreground">{hint}</p>
    </div>
  );
}

export default function AdminAuditTrailPage() {
  const [filters, setFilters] = useState<AuditFilters>(DEFAULT_FILTERS);
  const [summary, setSummary] = useState<AuditSummary | null>(null);
  const [options, setOptions] = useState<FilterOptions>({
    roles: [],
    modules: [],
    actions: [],
    severities: [],
    statuses: [],
    endpoints: [],
  });
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [selectedLog, setSelectedLog] = useState<AuditLog | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [exporting, setExporting] = useState('');

  // Typing and quick select changes settle before the logs are requested.
  // Null until the URL has been read, so the first request already uses the filters from the link.
  const [appliedFilters, setAppliedFilters] = useState<AuditFilters | null>(null);
  useEffect(() => {
    const fromUrl = filtersFromSearch(window.location.search);
    setFilters(fromUrl);
    setAppliedFilters(fromUrl);
  }, []);
  useEffect(() => {
    const timerId = window.setTimeout(() => setAppliedFilters(filters), FILTER_DEBOUNCE_MS);
    return () => window.clearTimeout(timerId);
  }, [filters]);
  useEffect(() => {
    if (!appliedFilters) {
      return;
    }
    const nextSearch = filtersToSearch(appliedFilters);
    if (nextSearch !== window.location.search) {
      window.history.replaceState(window.history.state, '', `${window.location.pathname}${nextSearch}`);
    }
  }, [appliedFilters]);

  // Only the newest request may update the table, so a slow earlier response never overwrites it.
  const logsRequestSeq = useRef(0);
  const [logsError, setLogsError] = useState('');
  const [metaError, setMetaError] = useState('');
  const loadMessage = logsError || metaError;

  const loadLogs = useCallback(async (activeFilters: AuditFilters) => {
    const requestSeq = ++logsRequestSeq.current;
    setRefreshing(true);
    try {
      const logsPayload = await apiFetch<LogsResponse>(`/api/audit/logs?${buildQuery(activeFilters)}`);
      if (requestSeq !== logsRequestSeq.current) {
        return;
      }
      setLogs(logsPayload.logs);
      setTotal(logsPayload.total);
      setTotalPages(Math.max(logsPayload.total_pages || 1, 1));
      setLogsError('');
    } catch (error) {
      if (requestSeq === logsRequestSeq.current) {
        setLogsError(error instanceof Error ? error.message : 'Audit trail data could not be loaded.');
      }
    } finally {
      if (requestSeq === logsRequestSeq.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  // Summary and filter choices do not depend on the filters: load them once and on Refresh.
  const loadMeta = useCallback(async () => {
    try {
      const [summaryPayload, optionsPayload] = await Promise.all([
        apiFetch<AuditSummary>('/api/audit/summary'),
        apiFetch<FilterOptions>('/api/audit/filter-options'),
      ]);
      setSummary(summaryPayload);
      setOptions(optionsPayload);
      setMetaError('');
    } catch (error) {
      setMetaError(error instanceof Error ? error.message : 'Audit trail data could not be loaded.');
    }
  }, []);

  useEffect(() => {
    if (appliedFilters) {
      void loadLogs(appliedFilters);
    }
  }, [appliedFilters, loadLogs]);

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

  const refreshAll = () => {
    void loadMeta();
    if (appliedFilters) {
      void loadLogs(appliedFilters);
    }
  };

  const activeFilterCount = NARROWING_FILTER_KEYS.filter((key) => filters[key] !== DEFAULT_FILTERS[key]).length;
  const shownPage = appliedFilters ?? filters;
  const firstRow = total ? (shownPage.page - 1) * shownPage.page_size + 1 : 0;
  const lastRow = Math.min(shownPage.page * shownPage.page_size, total);

  const updateFilter = (key: keyof AuditFilters, value: string | number | boolean) => {
    setFilters((current) => ({
      ...current,
      [key]: value,
      page: key === 'page' ? Number(value) : 1,
    }));
  };

  const clearFilters = () => {
    setFilters(DEFAULT_FILTERS);
  };

  const exportLogs = async (format: 'csv' | 'xlsx' | 'pdf') => {
    setExporting(format);
    try {
      const exportQuery = buildQuery(filters, false);
      await downloadApiFile(
        `/api/audit/export?format=${format}${exportQuery ? `&${exportQuery}` : ''}`,
        `audit-trail.${format}`,
      );
    } finally {
      setExporting('');
    }
  };

  const printAuditTrail = useCallback(() => {
    if (typeof window !== 'undefined') {
      window.print();
    }
  }, []);

  const moduleChart = summary?.activity_by_module || [];
  const roleChart = summary?.activity_by_role || [];
  const trendChart = summary?.activity_trend.map((item) => ({
    ...item,
    label: compactDate(item.date),
  })) || [];

  return (
    <DashboardLayout sidebarItems={adminSidebarItems} userRole="admin">
      <div className="space-y-4">
        <div className="flex flex-col gap-4 rounded-xl border border-border/80 bg-white/92 p-5 shadow-[0_24px_60px_-42px_rgba(15,23,42,0.28)] lg:flex-row lg:items-center lg:justify-between lg:gap-6">
          <div className="min-w-0 flex-1">
            <div className="inline-flex items-center gap-2 rounded-full border border-primary/12 bg-primary/6 px-3 py-1 text-xs font-semibold uppercase tracking-normal text-primary">
              <ShieldCheck className="size-4" />
              Admin Accountability
            </div>
            <h2 className="mt-4 text-2xl font-bold tracking-normal text-foreground">Audit Trail</h2>
            <p className="mt-2 max-w-3xl text-sm leading-6 text-muted-foreground">
              Centralized activity monitoring for authentication, database changes, learning modules, assessments, call simulations, coaching, analytics, and reports.
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap gap-2">
            <Button type="button" variant="outline" onClick={refreshAll} disabled={refreshing || loading}>
              {refreshing ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
              Refresh
            </Button>
            <Button type="button" variant="outline" onClick={() => void exportLogs('csv')} disabled={Boolean(exporting)}>
              {exporting === 'csv' ? <Loader2 className="size-4 animate-spin" /> : <Download className="size-4" />}
              CSV
            </Button>
            <Button type="button" variant="outline" onClick={() => void exportLogs('xlsx')} disabled={Boolean(exporting)}>
              {exporting === 'xlsx' ? <Loader2 className="size-4 animate-spin" /> : <FileSpreadsheet className="size-4" />}
              Excel
            </Button>
            <Button type="button" variant="outline" onClick={() => void exportLogs('pdf')} disabled={Boolean(exporting)}>
              {exporting === 'pdf' ? <Loader2 className="size-4 animate-spin" /> : <FileText className="size-4" />}
              PDF
            </Button>
            <Button type="button" variant="outline" onClick={printAuditTrail}>
              <Printer className="size-4" />
              Print
            </Button>
          </div>
        </div>

        {loadMessage ? (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">{loadMessage}</div>
        ) : null}

        <div className="dashboard-five-grid">
          <MetricTile label="Total Logs" value={summary?.total_logs ?? 0} hint="All persisted audit events" icon={<Activity className="size-5" />} />
          <MetricTile label="Logs Today" value={summary?.logs_today ?? 0} hint="Events since midnight UTC" icon={<RefreshCw className="size-5" />} />
          <MetricTile label="Failed Actions" value={summary?.failed_actions ?? 0} hint="Failed or rejected activity" icon={<AlertTriangle className="size-5" />} />
          <MetricTile label="Login Attempts" value={summary?.login_attempts ?? 0} hint="Successful and failed logins" icon={<ShieldCheck className="size-5" />} />
          <MetricTile label="Active Users Today" value={summary?.active_users_today ?? 0} hint="Distinct actors with logs" icon={<UserCheck className="size-5" />} />
        </div>

        <div className="grid gap-5 xl:grid-cols-[1.35fr_0.95fr]">
          <div className="data-card p-5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-foreground">User Activity Trend</h3>
                <p className="mt-1 text-sm text-muted-foreground">Daily platform activity volume.</p>
              </div>
              <Badge variant="info">Timeline</Badge>
            </div>
            <div className="mt-5 h-72">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={trendChart}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="label" stroke="#64748b" fontSize={12} />
                  <YAxis stroke="#64748b" fontSize={12} allowDecimals={false} />
                  <Tooltip />
                  <Line type="monotone" dataKey="count" stroke="#1d56d8" strokeWidth={3} dot={{ r: 3 }} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="data-card p-5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-foreground">Activity By Role</h3>
                <p className="mt-1 text-sm text-muted-foreground">Actor mix across Admin, Trainer, and Trainee.</p>
              </div>
              <Badge variant="neutral">Roles</Badge>
            </div>
            <p className="sr-only">
              {roleChart.map((entry) => `${labelize(String(entry.role))}: ${entry.count}`).join(', ')}
            </p>
            <div className="mt-5 h-72" aria-hidden="true">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={roleChart} dataKey="count" nameKey="role" innerRadius={58} outerRadius={92} paddingAngle={3}>
                    {roleChart.map((entry, index) => (
                      <Cell key={entry.role} fill={CHART_COLORS[index % CHART_COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip formatter={(value, name) => [value, labelize(String(name))]} />
                </PieChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>

        <div className="grid gap-5">
          <div className="data-card p-5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-foreground">Activity By Module</h3>
                <p className="mt-1 text-sm text-muted-foreground">Most active platform areas.</p>
              </div>
              <Badge variant="success">Modules</Badge>
            </div>
            <div className="mt-5 h-72">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={moduleChart}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                  <XAxis dataKey="module" stroke="#64748b" fontSize={11} interval={0} angle={-18} textAnchor="end" height={70} />
                  <YAxis stroke="#64748b" fontSize={12} allowDecimals={false} />
                  <Tooltip />
                  <Bar dataKey="count" radius={[6, 6, 0, 0]} fill="#11906f" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>

        <div className="data-card p-5">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <h3 className="text-base font-semibold text-foreground">Activity Logs</h3>
              <p className="mt-1 text-sm text-muted-foreground" role="status" aria-live="polite">
                {refreshing && !loading ? 'Updating results…' : `${total.toLocaleString()} log entries match the current filters.`}
              </p>
            </div>
            <div className="flex items-center gap-2 rounded-xl border border-border bg-white px-3 py-2 text-sm text-muted-foreground">
              <Search className="size-4" />
              <input aria-label="Search audit log"
                value={filters.search}
                onChange={(event) => updateFilter('search', event.target.value)}
                placeholder="Search user, module, action, entity"
                className="min-h-9 w-72 max-w-[60vw] bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
              />
            </div>
          </div>

          <div className="dashboard-form-grid mt-5 items-end">
            <FilterField label="Role">
              <select value={filters.role} onChange={(event) => updateFilter('role', event.target.value)} className={filterControlClass}>
                <option value="">All roles</option>
                {options.roles.map((role) => <option key={role} value={role}>{labelize(role)}</option>)}
              </select>
            </FilterField>
            <FilterField label="Module">
              <select value={filters.module} onChange={(event) => updateFilter('module', event.target.value)} className={filterControlClass}>
                <option value="">All modules</option>
                {options.modules.map((module) => <option key={module} value={module}>{module}</option>)}
              </select>
            </FilterField>
            <FilterField label="Action">
              <select value={filters.action_type} onChange={(event) => updateFilter('action_type', event.target.value)} className={filterControlClass}>
                <option value="">All actions</option>
                {options.actions.map((action) => <option key={action} value={action}>{labelize(action)}</option>)}
              </select>
            </FilterField>
            <FilterField label="Severity">
              <select value={filters.severity} onChange={(event) => updateFilter('severity', event.target.value)} className={filterControlClass}>
                <option value="">All severities</option>
                {options.severities.map((severity) => <option key={severity} value={severity}>{labelize(severity)}</option>)}
              </select>
            </FilterField>
            <FilterField label="Status">
              <select value={filters.status} onChange={(event) => updateFilter('status', event.target.value)} className={filterControlClass}>
                <option value="">All statuses</option>
                {options.statuses.map((statusValue) => <option key={statusValue} value={statusValue}>{labelize(statusValue)}</option>)}
              </select>
            </FilterField>
            <FilterField label="Endpoint">
              <input type="search" value={filters.endpoint} onChange={(event) => updateFilter('endpoint', event.target.value)} placeholder="/api/admin/users" className={filterControlClass} />
            </FilterField>
            <FilterField label="Request ID">
              <input type="search" value={filters.request_id} onChange={(event) => updateFilter('request_id', event.target.value)} placeholder="Paste a request ID" spellCheck={false} autoComplete="off" className={filterControlClass} />
            </FilterField>
            <FilterField label="From">
              <input type="date" value={filters.start_date} max={filters.end_date || undefined} onChange={(event) => updateFilter('start_date', event.target.value)} className={filterControlClass} />
            </FilterField>
            <FilterField label="To">
              <input type="date" value={filters.end_date} min={filters.start_date || undefined} onChange={(event) => updateFilter('end_date', event.target.value)} className={filterControlClass} />
            </FilterField>
            <FilterField label="Sort">
              <select value={filters.sort} onChange={(event) => updateFilter('sort', event.target.value as AuditFilters['sort'])} className={filterControlClass}>
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
              </select>
            </FilterField>
            <FilterField label="Rows per page">
              <select value={filters.page_size} onChange={(event) => updateFilter('page_size', Number(event.target.value))} className={filterControlClass}>
                <option value={25}>25</option>
                <option value={50}>50</option>
                <option value={100}>100</option>
              </select>
            </FilterField>
            <label className="flex min-h-11 items-center gap-2 text-sm text-foreground">
              <input
                type="checkbox"
                checked={!filters.hide_views}
                onChange={(event) => updateFilter('hide_views', !event.target.checked)}
                className="size-4 accent-primary"
              />
              Show page views
            </label>
            <Button type="button" variant="outline" onClick={clearFilters} disabled={activeFilterCount === 0}>
              {activeFilterCount ? `Clear ${activeFilterCount} ${activeFilterCount === 1 ? 'filter' : 'filters'}` : 'No filters applied'}
            </Button>
          </div>

          <div className="table-scroll-area mt-5 rounded-xl border border-border">
            <table className="w-full min-w-[900px] bg-white text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-normal text-muted-foreground">
                <tr>
                  <th className="px-4 py-3">Timestamp</th>
                  <th className="px-4 py-3">User</th>
                  <th className="px-4 py-3">Role</th>
                  <th className="px-4 py-3">Action</th>
                  <th className="px-4 py-3">Module</th>
                  <th className="px-4 py-3">Entity</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Severity</th>
                  <th className="px-4 py-3">Details</th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr>
                    <td colSpan={9} className="px-4 py-5 text-center text-muted-foreground">
                      <span className="inline-flex items-center gap-2"><Loader2 className="size-4 animate-spin" /> Loading audit logs...</span>
                    </td>
                  </tr>
                ) : logs.length ? logs.map((log) => (
                  <tr key={log.id} className="border-t border-border/70">
                    <td className="px-4 py-3 text-muted-foreground">{formatDate(log.timestamp)}</td>
                    <td className="px-4 py-3">
                      <div className="font-medium text-foreground">{log.user_name || 'System'}</div>
                      <div className="text-xs text-muted-foreground">{log.user_email || log.ip_address || 'No actor email'}</div>
                    </td>
                    <td className="px-4 py-3"><Badge variant="neutral">{labelize(log.role)}</Badge></td>
                    <td className="max-w-72 px-4 py-3">
                      <div className="font-medium text-foreground">{labelize(log.action_type)}</div>
                      {log.description ? <div className="line-clamp-1 text-xs text-muted-foreground" title={log.description}>{log.description}</div> : null}
                    </td>
                    <td className="px-4 py-3 text-muted-foreground">{log.module_name || 'System'}</td>
                    <td className="px-4 py-3 text-muted-foreground">{log.entity_type || 'Record'}{log.entity_id ? ` / ${log.entity_id.slice(0, 8)}` : ''}</td>
                    <td className="px-4 py-3"><Badge variant={statusVariant(log.status)}>{labelize(log.status)}</Badge></td>
                    <td className="px-4 py-3"><Badge variant={severityVariant(log.severity)}>{labelize(log.severity)}</Badge></td>
                    <td className="px-4 py-3">
                      <Button type="button" variant="ghost" size="sm" onClick={() => setSelectedLog(log)}>
                        <Eye className="size-4" />
                        Open
                      </Button>
                    </td>
                  </tr>
                )) : (
                  <tr>
                    <td colSpan={9} className="px-4 py-5 text-center text-muted-foreground">No audit logs match the current filters.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="text-sm text-muted-foreground">
              {total ? `Showing ${firstRow.toLocaleString()}–${lastRow.toLocaleString()} of ${total.toLocaleString()} · ` : ''}Page {shownPage.page} of {totalPages}
            </div>
            <div className="flex gap-2">
              <Button type="button" variant="outline" disabled={filters.page <= 1} onClick={() => updateFilter('page', 1)}>First</Button>
              <Button type="button" variant="outline" disabled={filters.page <= 1} onClick={() => updateFilter('page', filters.page - 1)}>Previous</Button>
              <Button type="button" variant="outline" disabled={filters.page >= totalPages} onClick={() => updateFilter('page', filters.page + 1)}>Next</Button>
              <Button type="button" variant="outline" disabled={filters.page >= totalPages} onClick={() => updateFilter('page', totalPages)}>Last</Button>
            </div>
          </div>
        </div>

        <Dialog open={Boolean(selectedLog)} onOpenChange={(open) => !open && setSelectedLog(null)}>
          <DialogContent size="lg">
            <DialogHeader>
              <DialogTitle>{selectedLog ? labelize(selectedLog.action_type) : 'Audit Log Details'}</DialogTitle>
              <DialogDescription>{selectedLog?.description || 'Structured audit event details.'}</DialogDescription>
            </DialogHeader>
            {selectedLog ? (
              <div className="space-y-6">
                <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                  <span className="font-medium text-foreground">{selectedLog.user_name || 'System'}</span>
                  <span>{labelize(selectedLog.role)}</span>
                  <span aria-hidden="true">·</span>
                  <time dateTime={selectedLog.timestamp || undefined}>{formatDate(selectedLog.timestamp)}</time>
                  <Badge variant={statusVariant(selectedLog.status)}>{labelize(selectedLog.status)}</Badge>
                  <Badge variant={severityVariant(selectedLog.severity)}>{labelize(selectedLog.severity)}</Badge>
                  <Button type="button" variant="outline" size="sm" className="ml-auto" onClick={printAuditTrail}>
                    <Printer className="size-4" />
                    Print
                  </Button>
                </div>

                <section>
                  <h4 className="mb-2 text-sm font-semibold text-foreground">Changes</h4>
                  {(() => {
                    const rows = buildChangeRows(selectedLog);
                    if (!rows.length) {
                      return <p className="text-sm text-muted-foreground">No field changes were recorded for this event.</p>;
                    }
                    return (
                      <div className="overflow-x-auto rounded-lg border border-border">
                        <table className="w-full text-sm">
                          <thead className="bg-muted/60 text-left text-xs font-medium text-muted-foreground">
                            <tr>
                              <th className="px-3 py-2">Field</th>
                              <th className="px-3 py-2">Before</th>
                              <th className="px-3 py-2">After</th>
                            </tr>
                          </thead>
                          <tbody>
                            {rows.map((row) => (
                              <tr key={row.field} className="border-t border-border/70 align-top">
                                <td className="px-3 py-2 font-medium text-foreground">{labelize(row.field)}</td>
                                <td className="break-all px-3 py-2 text-muted-foreground line-through decoration-rose-400/60">{formatAuditValue(row.before)}</td>
                                <td className="break-all px-3 py-2 text-foreground">{formatAuditValue(row.after)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    );
                  })()}
                </section>

                <section>
                  <h4 className="mb-2 text-sm font-semibold text-foreground">Details</h4>
                  <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
                    {([
                      ['Email', selectedLog.user_email],
                      ['Module', selectedLog.module_name],
                      ['Record', selectedLog.entity_type ? `${selectedLog.entity_type}${selectedLog.entity_id ? ` / ${selectedLog.entity_id}` : ''}` : selectedLog.entity_id],
                      ['Batch', selectedLog.batch_id],
                      ['Trainee', selectedLog.trainee_id],
                      ['Trainer', selectedLog.trainer_id],
                      ['Request', selectedLog.http_method || selectedLog.endpoint ? `${selectedLog.http_method || ''} ${selectedLog.endpoint || ''}`.trim() : null],
                      ['HTTP status', selectedLog.http_status?.toString()],
                      ['IP address', selectedLog.ip_address],
                      ['Device', selectedLog.device_type],
                      ['Session', selectedLog.session_id ? `${selectedLog.session_id.slice(0, 8)}…` : null],
                      ['Request ID', selectedLog.request_id],
                    ] as Array<[string, string | null | undefined]>)
                      .filter(([, value]) => Boolean(value))
                      .map(([label, value]) => (
                        <div key={label} className="min-w-0">
                          <dt className="text-xs text-muted-foreground">{label}</dt>
                          <dd className="mt-0.5 break-words font-medium text-foreground">{value}</dd>
                        </div>
                      ))}
                  </dl>
                </section>

                <details className="rounded-lg border border-border">
                  <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-foreground">Raw event data</summary>
                  <div className="space-y-3 border-t border-border p-3">
                    <JsonBlock value={{ old_data: selectedLog.old_data, new_data: selectedLog.new_data }} />
                    <JsonBlock value={{ ...selectedLog.metadata, browser_info: selectedLog.browser_info }} />
                  </div>
                </details>
              </div>
            ) : null}
          </DialogContent>
        </Dialog>
      </div>
    </DashboardLayout>
  );
}
