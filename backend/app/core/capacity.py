"""Bound request memory and reject new expensive work before exhausting a node."""
from pathlib import Path
from contextlib import contextmanager
import asyncio

import psutil
from fastapi import HTTPException
from starlette.responses import JSONResponse

from backend.app.core.config import get_settings


@contextmanager
def single_node_lock():
    """Process-local run/stream state requires one production process per DB."""
    settings = get_settings()
    if settings.app.environment == 'development':
        yield
        return
    import fcntl
    directory = Path(settings.db_path).resolve().parent
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ('.semagist-' + Path(settings.db_path).name + '.lock')).open('a') as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('Semagist requires one worker and one app replica per SQLite database.') from error
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def available_memory_bytes():
    """Honor Linux container limits as well as the host's available memory."""
    available = psutil.virtual_memory().available
    root = Path('/sys/fs/cgroup')
    directories = {root, root / 'memory'}
    try:
        for line in Path('/proc/self/cgroup').read_text().splitlines():
            _, controllers, relative = line.split(':', 2)
            base = root if not controllers else root / 'memory' if 'memory' in controllers.split(',') else None
            if base is not None:
                directory = base / relative.lstrip('/')
                while directory.is_relative_to(base):
                    directories.add(directory)
                    if directory == base:
                        break
                    directory = directory.parent
    except (OSError, ValueError):
        pass
    for directory in directories:
        for limit_name, usage_name in (('memory.max', 'memory.current'),
                                       ('memory.limit_in_bytes', 'memory.usage_in_bytes')):
            try:
                limit = int((directory / limit_name).read_text().strip())
                usage = int((directory / usage_name).read_text().strip())
                available = min(available, max(0, limit - usage))
            except (OSError, ValueError):
                continue
    return available


def ensure_work_capacity():
    """Called before quota consumption; reads/cancellation remain available."""
    settings = get_settings()
    capacity = settings.capacity
    directory = Path(settings.db_path).resolve().parent
    if (available_memory_bytes() < capacity.min_available_memory_bytes or
            psutil.disk_usage(str(directory)).free < capacity.min_free_disk_bytes):
        raise HTTPException(503, 'Research capacity is temporarily unavailable. Please retry shortly.',
                            headers={'Retry-After': '5'})


class RequestCapacity:
    """Pure ASGI: bound bodies before JSON parsing, preserve streaming responses."""
    def __init__(self, app):
        self.app = app
        self.active = 0
        self.max_body_bytes = 3 * 1024 * 1024
        self.body_timeout_seconds = 30

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] == '/api/v1/health':
            return await self.app(scope, receive, send)
        capacity = get_settings().capacity
        # Leave cancellation usable when all other HTTP slots are occupied.
        cancellation = scope['method'] == 'POST' and scope['path'].startswith('/api/v1/agent/runs/') and scope['path'].endswith('/cancel')
        if self.active >= capacity.max_http_requests and not cancellation:
            return await JSONResponse({'detail': 'Server is busy. Please retry shortly.'}, status_code=503,
                                      headers={'Retry-After': '2'})(scope, receive, send)
        self.active += 1
        try:
            if scope['method'] in {'POST', 'PUT', 'PATCH', 'DELETE'}:
                for name, value in scope.get('headers', []):
                    if name == b'content-length':
                        try:
                            length = int(value)
                        except ValueError:
                            length = -1
                        if length < 0:
                            return await JSONResponse({'detail': 'Invalid Content-Length'}, status_code=400)(scope, receive, send)
                        if length > self.max_body_bytes:
                            return await self.too_large(scope, receive, send)
                body = bytearray()
                try:
                    async with asyncio.timeout(self.body_timeout_seconds):
                        while True:
                            message = await receive()
                            if message['type'] == 'http.disconnect':
                                return
                            chunk = message.get('body', b'')
                            if len(body) + len(chunk) > self.max_body_bytes:
                                return await self.too_large(scope, receive, send)
                            body.extend(chunk)
                            if not message.get('more_body', False):
                                break
                except TimeoutError:
                    return await JSONResponse({'detail': 'Request body timed out'}, status_code=408)(scope, receive, send)
                delivered = False
                async def bounded_receive():
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
                    return await receive()
                await self.app(scope, bounded_receive, send)
            else:
                await self.app(scope, receive, send)
        finally:
            self.active -= 1

    async def too_large(self, scope, receive, send):
        return await JSONResponse({'detail': 'Request body exceeds the 3 MiB limit'}, status_code=413)(scope, receive, send)
