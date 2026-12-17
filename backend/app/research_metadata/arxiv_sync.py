"""Resumable, scoped official OAI-PMH arXivRaw harvesting.

SQLite commits records and continuation together. A crash may replay a request,
never skip its records. The advisory writer lock is released by the OS on exit.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
import fcntl
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET

import httpx

from backend.app.core.http import http_session, retry_delay
from backend.app.retrieval.arxiv_gateway import gateway
from .local_index import (
    OAI_ENDPOINT,
    _clean_space,
    _normalize_categories,
    _normalize_snapshot_row,
    _parse_version_date,
    local_index,
)

log = logging.getLogger(__name__)
NS = {"o": "http://www.openarchives.org/OAI/2.0/", "r": "http://arxiv.org/OAI/arXivRaw/"}


class OAIError(ValueError):
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code


class OAIDeferred(RuntimeError):
    def __init__(self, retry_after: float):
        self.retry_after = float(retry_after)
        super().__init__(f"OAI request deferred for {int(self.retry_after)}s")


def read_state(conn):
    row = conn.execute("SELECT value FROM sync_state WHERE key='sync_v2'").fetchone()
    return json.loads(row[0]) if row else {"scopes": {}}


def write_state(conn, state):
    conn.execute("INSERT OR REPLACE INTO sync_state VALUES('sync_v2', ?)", (json.dumps(state),))


def max_age():
    return max(300, float(os.getenv("ARXIV_LOCAL_INDEX_MAX_AGE_SECONDS") or 172800))


def sync_interval():
    return min(max_age(), max(300, float(os.getenv("ARXIV_LOCAL_INDEX_SYNC_INTERVAL_SECONDS") or 21600)))


def coverage_ready(state):
    from .scope import supported_codes
    codes = supported_codes()
    scopes = state.get("scopes", {})
    if state.get("cycle_started") or state.get("status") == "catching_up":
        return False
    return bool(codes) and all(scopes.get(c, {}).get("complete") for c in codes) and (
        time.time() - float(state.get("coverage_completed_at", 0)) <= max_age()
    )


@contextmanager
def writer_lock(index):
    index.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with index.path.with_suffix(index.path.suffix + ".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def envelope(content):
    root = ET.fromstring(content)
    if root.tag != '{' + NS['o'] + '}OAI-PMH':
        raise ValueError("Invalid OAI-PMH response envelope")
    error = root.find('o:error', NS)
    if error is not None:
        raise OAIError(error.get('code', 'unknown'), _clean_space(error.text))
    return root


def parse_page(content, verb="ListRecords"):
    root = envelope(content)
    page = root.find('o:' + verb, NS)
    if page is None:
        raise ValueError(f"Missing OAI {verb}")
    rows, deleted = [], []
    for record in page.findall('o:record', NS):
        header = record.find('o:header', NS)
        identifier = header.findtext('o:identifier', '', NS) if header is not None else ''
        if not identifier.startswith('oai:arXiv.org:'):
            raise ValueError("Invalid arXiv OAI identifier")
        base = identifier.removeprefix('oai:arXiv.org:')
        if not re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})', base):
            raise ValueError("Invalid arXiv ID")
        datestamp = header.findtext('o:datestamp', '', NS)
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?', datestamp):
            raise ValueError('Invalid OAI datestamp')
        datetime.fromisoformat(datestamp.replace('Z', '+00:00'))
        if header.get('status') == 'deleted':
            deleted.append(base)
            continue
        raw = record.find('o:metadata/r:arXivRaw', NS)
        if raw is None:
            raise ValueError("Expected arXivRaw metadata with version history")
        def field(name):
            return _clean_space(raw.findtext('r:' + name, '', NS))
        versions = []
        for version in raw.findall('r:version', NS):
            name = version.get('version', '')
            if not re.fullmatch(r'v[1-9]\d*', name):
                raise ValueError("Invalid arXiv version")
            created = version.findtext('r:date', '', NS)
            if not _parse_version_date(created) or any(v['version'] == name for v in versions):
                raise ValueError('Invalid or duplicate arXiv version history')
            versions.append({'version': name, 'created': created})
        versions.sort(key=lambda v: int(v['version'][1:]))
        if not versions or field('id') != base:
            raise ValueError("Missing versions or mismatched arXiv ID")
        raw_cats = field('categories')
        if not raw_cats:
            raise ValueError("Incomplete arXivRaw record")
        if not _normalize_categories(raw_cats):
            # Legacy/unsubcategorized code outside supported taxonomy: inspect only, never persist.
            deleted.append(base)
            continue
        obj = {name: field(name) for name in ('id', 'title', 'authors', 'categories', 'abstract', 'doi', 'license')}
        obj.update(versions=versions, update_date=versions[-1]['created'])
        row = _normalize_snapshot_row(obj)
        if row is None or not row['published'] or not row['updated']:
            raise ValueError("Incomplete arXivRaw record")
        rows.append(row)
    token_el = page.find('o:resumptionToken', NS)
    token = (token_el.text or '').strip() if token_el is not None else ''
    if not rows and not deleted:
        raise ValueError("Empty OAI ListRecords; expected noRecordsMatch")
    return rows, deleted, token or None


def _read_next_request(index):
    with index.db() as conn:
        row = conn.execute("SELECT value FROM sync_state WHERE key='oai_next_request'").fetchone()
    return float(row[0]) if row else 0.0


def _write_next_request(index, timestamp: float):
    with index.db() as conn:
        conn.execute("INSERT OR REPLACE INTO sync_state VALUES('oai_next_request', ?)", (str(timestamp),))


def _save_state(index, state):
    with index.db() as conn:
        write_state(conn, state)


def _save_error_state(index, error: str):
    with index.db() as conn:
        saved = read_state(conn)
        saved.update(status='error', last_error=error, updated_at=time.time())
        write_state(conn, saved)


def _save_deferred_state(index, retry_after: float):
    with index.db() as conn:
        saved = read_state(conn)
        saved.update(status='deferred', retry_after=retry_after, updated_at=time.time())
        write_state(conn, saved)


def _finalize_repair_state(index, state):
    with index.db() as conn:
        more = conn.execute("SELECT 1 FROM missing_records LIMIT 1").fetchone()
        state.update(status="repairing" if more else "repaired", last_error=None, updated_at=time.time())
        write_state(conn, state)
    return bool(more)


def _commit_final_state(index, state):
    with index.db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            write_state(conn, state)
            if state.get('status') == 'complete' and coverage_ready(state):
                stamp = datetime.fromtimestamp(state['coverage_completed_at'], UTC).isoformat()
                conn.execute("INSERT OR REPLACE INTO sync_state VALUES('last_oai_sync', ?)", (stamp,))
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


async def _request(client, index, endpoint, params, pace):
    # Persist spacing before every attempt, including retries and process restarts.
    for attempt in range(4):
        next_at = await asyncio.to_thread(_read_next_request, index)
        wait = next_at - time.time()
        if wait > 60:
            raise OAIDeferred(wait)
        if wait > 0:
            await asyncio.sleep(wait)
        await locked_write(_write_next_request, index, time.time() + pace)
        response = None
        try:
            async with gateway().slot(endpoint), asyncio.timeout(80):
                async with client.stream("GET", endpoint, params=params, timeout=httpx.Timeout(60, connect=10),
                    headers={"User-Agent": "Semagist/1.0 (scoped arXiv metadata index)"}) as response:
                    await asyncio.to_thread(
                        gateway().response,
                        endpoint,
                        response.status_code,
                        retry_delay(response, 0, maximum=86400),
                    )
                    response.raise_for_status()
                    chunks, size = [], 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > 64 * 1024 * 1024:
                            raise ValueError("OAI response exceeds 64 MiB")
                        chunks.append(chunk)
            return b"".join(chunks)
        except (TimeoutError, httpx.TransportError, httpx.HTTPStatusError):
            if response is None and attempt == 3:
                await asyncio.to_thread(gateway().response, endpoint, 'transport_error')
            if response is not None and response.is_error and response.status_code not in (429, 500, 502, 503, 504):
                raise
            delay = retry_delay(response, attempt, maximum=315360000)
            if delay is None or delay > 60:
                # Persist long Retry-After without blocking shutdown for an hour.
                await locked_write(_write_next_request, index, time.time() + (delay if delay is not None else 315360000))
                raise
            await locked_write(_write_next_request, index, time.time() + max(pace, delay))
            if attempt == 3:
                raise
    raise RuntimeError("OAI request retries exhausted")


async def discover_sets(client, index, endpoint, pace):
    sets, token, seen = set(), None, set()
    while True:
        params = {'verb': 'ListSets', 'resumptionToken': token} if token else {'verb': 'ListSets'}
        root = envelope(await _request(client, index, endpoint, params, pace))
        page = root.find('o:ListSets', NS)
        if page is None:
            raise ValueError('Missing OAI ListSets')
        sets.update(_clean_space(el.text) for el in page.findall('o:set/o:setSpec', NS))
        token = _clean_space(page.findtext('o:resumptionToken', '', NS))
        if not token:
            return sets
        if token in seen:
            raise ValueError('Repeated ListSets continuation')
        seen.add(token)


def select_sets(codes, available):
    from .scope import ALIASES
    result = {}
    for code in sorted(codes):
        canonical = ALIASES.get(code, code)
        suffix = ':' + canonical.replace('.', ':')
        matches = [s for s in available if s.endswith(suffix)]
        if not matches and canonical != code:
            matches = [s for s in available if s.endswith(':' + code.replace('.', ':'))]
        if len(matches) != 1:
            raise ValueError(f'No unique official OAI set for category {code}')
        result[code] = matches[0]
    return result


async def sync_once(index=None, *, codes=None, from_date=None, until_date=None, set_spec=None,
                    max_pages=50, endpoint=OAI_ENDPOINT, pace_seconds=3.0):
    from .scope import supported_codes, equivalent_codes
    index = index or local_index()
    codes = set(supported_codes() if codes is None else codes)
    harvest_codes = equivalent_codes(codes)
    if not codes:
        return {'status': 'empty_scope', 'pages': 0, 'upserted': 0}
    for value in (from_date, until_date):
        if value:
            date.fromisoformat(value)
    if from_date and until_date and from_date > until_date:
        raise ValueError('from_date must not follow until_date')
    if until_date and until_date > datetime.now(UTC).date().isoformat():
        raise ValueError('until_date must not be in the future')
    if max_pages < 1:
        raise ValueError('max_pages must be positive')
    pace = max(0, pace_seconds)
    with writer_lock(index) as acquired:
        if not acquired:
            return {'status': 'busy', 'pages': 0, 'upserted': 0}
        state, missing = await locked_write(load_checkpoint, index, max_pages)
        interval = sync_interval()
        manual = bool(from_date or until_date or set_spec)
        scopes = state.setdefault('scopes', {})
        recent_date = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
        pending = [
            c for c in codes
            if scopes.get(c, {}).get('request')
            or not scopes.get(c, {}).get('complete')
            or scopes[c].get('watermark', '') < recent_date
            or time.time() - scopes[c].get('checked_at', 0) >= interval
        ]
        if not pending and not coverage_ready(state) and not state.get('cycle_started'):
            pending = list(codes)
        if not manual and not pending and not missing and not state.get('cycle_started'):
            return {'status': 'fresh', 'pages': 0, 'upserted': 0, 'has_more': False}
        pages, upserted = 0, 0
        try:
            async with http_session() as client:
                # A local deletion is repaired by ID even inside the freshness window.
                for base in missing:
                    params = {"verb": "GetRecord", "identifier": "oai:arXiv.org:" + base,
                              "metadataPrefix": "arXivRaw"}
                    try:
                        rows, deleted, token = parse_page(await _request(client, index, endpoint, params, pace), "GetRecord")
                    except OAIError as exc:
                        if exc.code == "idDoesNotExist":
                            rows, deleted, token = [], [base], None
                        else:
                            raise
                    if token or [r["base_id"] for r in rows] + deleted != [base]:
                        raise ValueError("Unexpected OAI repair result")
                    kept = [r for r in rows if set(r["categories_text"].split()) & harvest_codes]
                    upserted += await locked_write(commit_page, index, kept, [] if kept else [base], state)
                    pages += 1
                if missing and (pages == max_pages or (not pending and not state.get('cycle_started'))):
                    more = await locked_write(_finalize_repair_state, index, state)
                    return {"status": state["status"], "pages": pages, "upserted": upserted,
                            "has_more": bool(more or pending or state.get('cycle_started'))}
                cached = state.get('set_specs', {})
                if codes <= cached.keys() and time.time() - state.get('sets_checked_at', 0) < 86400:
                    mapping = {c: cached[c] for c in codes}
                else:
                    sets = await discover_sets(client, index, endpoint, pace)
                    mapping = select_sets(codes, sets)
                    state.update(set_specs=mapping, sets_checked_at=time.time())
                await locked_write(_save_state, index, state)
                if set_spec:
                    mapping = {c: s for c, s in mapping.items() if s == set_spec}
                    if not mapping:
                        raise ValueError('set_spec must be an official supported category set')
                # Continue interrupted full cycles rather than starting a fresh timestamp.
                if not state.get('cycle_started') and not (manual and set_spec and coverage_ready(state)):
                    state['cycle_started'] = time.time()
                scopes = state.setdefault('scopes', {})
                # Aliases share one authoritative OAI set and one checkpoint.
                for spec in sorted(set(mapping.values())):
                    members = sorted(c for c, value in mapping.items() if value == spec)
                    best = max(
                        (scopes.get(c, {}) for c in members),
                        key=lambda x: (bool(x.get('request')), bool(x.get('complete')), x.get('checked_at', 0)),
                    )
                    for member in members:
                        scopes[member] = best
                pending_set = set(pending)
                groups = [(spec, sorted(c for c, value in mapping.items() if value == spec))
                          for spec in sorted(set(mapping.values()))]
                groups.sort(key=lambda item: (0 if scopes.get(item[1][0], {}).get('request') else 1, item[0]))
                cycle_started = state.get('cycle_started', 0)
                for spec, members in groups:
                    code = members[0]
                    scope = scopes.setdefault(code, {})
                    any_pending = any(m in pending_set for m in members)
                    if not manual and not scope.get('request') and (scope.get('checked_at', 0) >= cycle_started or not any_pending):
                        continue
                    if manual and scope.get('request'):
                        request = scope['request']
                        if (from_date and request.get('from') != from_date) or (until_date and request.get('until') != until_date):
                            raise ValueError('Cannot override an unfinished scoped harvest')
                    if not scope.get('request'):
                        lower = from_date or (scope.get('watermark') if scope.get('complete') else None)
                        # OAI dates are inclusive. Re-read the last (possibly partial) day.
                        end = until_date or datetime.now(UTC).date().isoformat()
                        if scope.get('complete') and not lower <= scope['watermark'] <= end:
                            raise ValueError('Manual harvest would skip updates or move the watermark backwards')
                        scope['request'] = {'verb': 'ListRecords', 'metadataPrefix': 'arXivRaw', 'set': spec, 'until': end}
                        if lower:
                            scope['request']['from'] = lower
                        scope['baseline'] = not lower
                        scope['end'] = end
                    params = {'verb': 'ListRecords', 'resumptionToken': scope['token']} if scope.get('token') else scope['request']
                    while pages < max_pages:
                        try:
                            rows, deleted, token = await asyncio.to_thread(parse_page, await _request(client, index, endpoint, params, pace))
                        except OAIError as exc:
                            if exc.code == 'noRecordsMatch' and not scope.get('token'):
                                rows, deleted, token = [], [], None
                            elif exc.code == 'badResumptionToken' and scope.get('token'):
                                scope.pop('token', None)
                                scope.pop('token_history', None)
                                await locked_write(_save_state, index, state)
                                raise
                            else:
                                raise
                        token_hash = hashlib.sha256(token.encode()).hexdigest() if token else None
                        history = scope.setdefault('token_history', [])
                        if token_hash and token_hash in history:
                            raise ValueError('Repeated ListRecords continuation')
                        if token_hash:
                            history.append(token_hash)
                        # Retain only website categories, but remove obsolete membership.
                        kept = [r for r in rows if set(r['categories_text'].split()) & harvest_codes]
                        kept_ids = {r['base_id'] for r in kept}
                        removed = deleted + [r['base_id'] for r in rows if r['base_id'] not in kept_ids]
                        scope['token'] = token
                        scope['pages'] = scope.get('pages', 0) + 1
                        if not token:
                            if scope.pop('baseline', False):
                                scope['complete'] = True
                            scope['checked_at'] = time.time()
                            scope['watermark'] = scope.pop('end')
                            scope.pop('request', None)
                            scope.pop('token_history', None)
                        state.update(status='syncing', current_category=code, last_error=None, updated_at=time.time())
                        upserted += await locked_write(commit_page, index, kept, removed, state)
                        log.info('arXiv metadata category=%s pages=%s records=%s continuing=%s', code, scope['pages'], len(kept), bool(token))
                        pages += 1
                        if not token:
                            break
                        params = {'verb': 'ListRecords', 'resumptionToken': token}
                    if pages >= max_pages:
                        break
            catch_up = False
            cycle_started = state.get('cycle_started')
            if all(not scopes.get(c, {}).get('request') and (
                cycle_started is None or scopes.get(c, {}).get('checked_at', 0) >= cycle_started or c not in pending_set
            ) for c in codes):
                all_complete = all(scopes.get(c, {}).get('complete') for c in codes)
                if codes == set(supported_codes()) and all_complete:
                    # A lengthy bootstrap can leave the first categories stale.
                    cutoff = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
                    oldest = min(scopes[c]['checked_at'] for c in codes)
                    catch_up = (time.time() - oldest >= interval
                                or any(scopes[c]['watermark'] < cutoff for c in codes))
                    if not catch_up:
                        state['coverage_completed_at'] = oldest
                state.pop('cycle_started', None)
                state['status'] = 'catching_up' if catch_up else ('complete' if all_complete else 'partial')
            await locked_write(_commit_final_state, index, state)
            return {'status': state['status'], 'pages': pages, 'upserted': upserted,
                    'has_more': catch_up or bool(state.get('cycle_started')), 'total_papers': await asyncio.to_thread(index.paper_count)}
        except OAIDeferred as exc:
            await locked_write(_save_deferred_state, index, exc.retry_after)
            return {'status': 'deferred', 'retry_after': exc.retry_after, 'pages': pages, 'upserted': upserted, 'has_more': True}
        except Exception as exc:
            # Reload last committed checkpoint: in-memory mutations may not have committed.
            error = f'OAI HTTP {exc.response.status_code}' if isinstance(exc, httpx.HTTPStatusError) else str(exc)[:500] or type(exc).__name__
            try:
                await locked_write(_save_error_state, index, error)
            except sqlite3.Error:
                log.warning('Could not persist arXiv sync error state: %s', error)
            log.warning('arXiv metadata sync failed: %s', error)
            raise


def load_checkpoint(index, max_pages):
    with index.db() as conn:
        missing = conn.execute("SELECT base_id FROM missing_records LIMIT ?", (max_pages,))
        return read_state(conn), [row[0] for row in missing]


async def locked_write(operation, *args):
    # Cancellation must not release the writer lock during schema or page writes.
    commit = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(commit)
    except asyncio.CancelledError:
        await commit
        raise


def commit_page(index, kept, removed, state):
    with index.db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            changed = index.upsert_records(kept, connection=conn)
            conn.executemany('DELETE FROM missing_records WHERE base_id=?', [(r['base_id'],) for r in kept])
            conn.executemany('DELETE FROM papers WHERE base_id=?', [(x,) for x in removed])
            # Upstream deletions are intentional and must never be resurrected.
            conn.executemany('DELETE FROM missing_records WHERE base_id=?', [(x,) for x in removed])
            write_state(conn, state)
            conn.execute('COMMIT')
            return changed
        except BaseException:
            conn.execute('ROLLBACK')
            raise


async def sync_loop():
    failures = 0
    while True:
        try:
            result = await sync_once()
            failures = 0
            delay = 3 if result.get('has_more') else sync_interval()
            if result['status'] == 'busy':
                delay = 30
            elif result['status'] == 'deferred':
                delay = min(3600, max(3, float(result.get('retry_after', 30))))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning('arXiv background sync will retry (%s)', type(exc).__name__)
            failures += 1
            delay = min(3600, 30 * 2 ** min(failures - 1, 7))
        await asyncio.sleep(delay)
