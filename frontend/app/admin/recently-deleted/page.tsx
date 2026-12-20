'use client';

import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';

import { adminSidebarItems } from '@/app/admin/nav';
import { DashboardLayout } from '@/app/components/DashboardLayout';
import { Button } from '@/app/components/ui/button';
import { apiFetch } from '@/app/utils/api';

type DeletedItem = {
  id: string;
  entity_type: string;
  entity_id: string;
  label: string;
  deleted_by: string | null;
  deleted_at: string | null;
  expires_at: string | null;
};

type RecycleBinResponse = { items: DeletedItem[]; retention_days: number };

const TYPE_LABELS: Record<string, string> = {
  user: 'User',
  microlearning_module: 'Microlearning module',
  microlearning_topic_category: 'Topic category',
  assessment_category: 'Assessment category',
  lob: 'Line of business',
  mcq_category: 'MCQ category',
  mcq_question: 'MCQ question',
  mcq_assessment: 'Assigned assessment',
  scenario_variation: 'Scenario variation',
};

function formatDate(value: string | null) {
  if (!value) return '—';
  // Backend timestamps are naive UTC.
  const date = new Date(value.endsWith('Z') ? value : `${value}Z`);
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

function daysLeft(value: string | null) {
  if (!value) return null;
  const ms = new Date(value.endsWith('Z') ? value : `${value}Z`).getTime() - Date.now();
  return Math.max(0, Math.ceil(ms / 86_400_000));
}

export default function RecentlyDeletedPage() {
  const [items, setItems] = useState<DeletedItem[]>([]);
  const [retentionDays, setRetentionDays] = useState(30);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<RecycleBinResponse>('/api/admin/recycle-bin');
      setItems(data.items);
      setRetentionDays(data.retention_days);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load deleted items');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function restore(item: DeletedItem) {
    if (!window.confirm(`Restore "${item.label}"? It becomes active again for everyone who had access.`)) return;
    setBusyId(item.id);
    try {
      await apiFetch(`/api/admin/recycle-bin/${item.id}/restore`, { method: 'POST' });
      setItems((current) => current.filter((entry) => entry.id !== item.id));
      toast.success(`${item.label} restored`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Restore failed');
    } finally {
      setBusyId(null);
    }
  }

  async function purge() {
    const confirmed = window.confirm(
      `Permanently remove microlearning modules deleted more than ${retentionDays} days ago, with their assignments, accomplishments and files?\n\nThis cannot be undone.`,
    );
    if (!confirmed) return;
    setBusyId('purge');
    try {
      const result = await apiFetch<{ purged: { label: string }[] }>('/api/admin/recycle-bin/purge-expired', {
        method: 'POST',
      });
      toast.success(
        result.purged.length
          ? `${result.purged.length} expired module${result.purged.length === 1 ? '' : 's'} removed`
          : 'Nothing expired to remove',
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Purge failed');
    } finally {
      setBusyId(null);
    }
  }

  return (
    <DashboardLayout sidebarItems={adminSidebarItems} userRole="admin">
      <div className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-tight text-foreground">Recently deleted</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
              Deleted users, modules, categories and assessments stay here for {retentionDays} days. Restore puts them back
              as they were. Every delete and restore is in the Audit Trail.
            </p>
          </div>
          <Button variant="outline" onClick={() => void purge()} disabled={busyId !== null}>
            Remove expired modules
          </Button>
        </div>

        <div className="overflow-x-auto rounded-xl border border-border bg-card">
          <table className="w-full text-sm">
            <thead className="border-b border-border text-left text-muted-foreground">
              <tr>
                <th scope="col" className="px-4 py-3 font-medium">Item</th>
                <th scope="col" className="px-4 py-3 font-medium">Type</th>
                <th scope="col" className="px-4 py-3 font-medium">Deleted by</th>
                <th scope="col" className="px-4 py-3 font-medium">Deleted</th>
                <th scope="col" className="px-4 py-3 text-right font-medium">Days left</th>
                <th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-muted-foreground">Loading</td>
                </tr>
              ) : error ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center">
                    <p className="text-destructive">{error}</p>
                    <Button variant="ghost" size="sm" className="mt-2" onClick={() => void load()}>
                      Try again
                    </Button>
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-muted-foreground">
                    Nothing deleted in the last {retentionDays} days
                  </td>
                </tr>
              ) : (
                items.map((item) => (
                  <tr key={item.id} className="border-b border-border last:border-0">
                    <td className="max-w-xs truncate px-4 py-3 font-medium text-foreground" title={item.label}>
                      {item.label}
                    </td>
                    <td className="px-4 py-3 text-muted-foreground">{TYPE_LABELS[item.entity_type] ?? item.entity_type}</td>
                    <td className="px-4 py-3 text-muted-foreground">{item.deleted_by ?? '—'}</td>
                    <td className="px-4 py-3 text-muted-foreground">{formatDate(item.deleted_at)}</td>
                    <td className="px-4 py-3 text-right font-mono tabular-nums text-muted-foreground">
                      {daysLeft(item.expires_at) ?? '—'}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Button size="sm" variant="outline" onClick={() => void restore(item)} disabled={busyId !== null}>
                        {busyId === item.id ? 'Restoring' : 'Restore'}
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </DashboardLayout>
  );
}
