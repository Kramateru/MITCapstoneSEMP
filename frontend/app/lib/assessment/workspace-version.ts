import 'server-only'

import { createHash } from 'node:crypto'

import { NextResponse } from 'next/server'

import { createSupabaseAdminClient } from './supabase-admin'
import type { BackendSessionUser } from './types'

// Same scheme as backend/services/workspace_version.py: a trigger-bumped version counter
// (supabase/assessment_module_v5_cache_version.sql) lets a poll get 304 after one query.
// Without the table every response is built in full.
const WORKSPACE_SCOPE = 'assessment_workspace'
const CACHE_CONTROL = 'private, no-cache'
const MISSING_TABLE_RECHECK_MS = 10 * 60 * 1000

let missingSince: number | null = null

async function readWorkspaceVersion(): Promise<string | null> {
  if (missingSince !== null && Date.now() - missingSince < MISSING_TABLE_RECHECK_MS) {
    return null
  }
  try {
    const { data, error } = await createSupabaseAdminClient()
      .from('cache_versions')
      .select('version')
      .eq('scope', WORKSPACE_SCOPE)
      .maybeSingle()
    if (error || !data) {
      missingSince = Date.now()
      return null
    }
    missingSince = null
    return String(data.version)
  } catch {
    missingSince = Date.now()
    return null
  }
}

function workspaceEtag(version: string, sessionUser: BackendSessionUser) {
  // The user is part of the tag: browsers do not key their cache by Authorization.
  const userKey = createHash('sha256').update(`${sessionUser.userId}|${sessionUser.role}`).digest('hex').slice(0, 16)
  return `W/"ws${version}-${userKey}"`
}

/** 304 when the caller's If-None-Match is current; otherwise the built body, tagged.
 * The version is read before building, so a write during the build never yields a stale 304. */
export async function conditionalWorkspaceJson(
  request: Request,
  sessionUser: BackendSessionUser,
  build: () => Promise<unknown>,
) {
  const version = await readWorkspaceVersion()
  if (version === null) {
    return NextResponse.json(await build())
  }
  const etag = workspaceEtag(version, sessionUser)
  const headers = { ETag: etag, 'Cache-Control': CACHE_CONTROL }
  const ifNoneMatch = request.headers.get('if-none-match') || ''
  if (ifNoneMatch.split(',').some((candidate) => candidate.trim() === etag)) {
    return new Response(null, { status: 304, headers })
  }
  return NextResponse.json(await build(), { headers })
}
