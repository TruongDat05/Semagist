"""Serve the built website beside its API, including authenticated SPA deep links."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException


_SPA_ROUTES = {'', 'workspace', 'admin', 'checkout', 'payment/checkout', 'payment/success', 'payment/cancel'}


def _apply_static_cache_headers(response, path: str, is_spa: bool):
    normalized = path.strip('./')
    media_type = str(getattr(response, 'media_type', '') or '').lower()
    if is_spa or normalized in ('', 'index.html') or media_type.startswith('text/html'):
        response.headers['Cache-Control'] = 'no-cache, must-revalidate'
    elif normalized.startswith('assets/'):
        response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    else:
        response.headers['Cache-Control'] = 'public, max-age=300, must-revalidate'
    return response


class WebsiteFiles(StaticFiles):
    async def get_response(self, path, scope):
        # Unknown API requests must keep their HTTP contract, never receive HTML.
        if path == 'api' or path.startswith('api/'):
            raise HTTPException(404)
        normalized = path.lstrip('/')
        try:
            response = await super().get_response(path, scope)
            return _apply_static_cache_headers(response, normalized, False)
        except HTTPException as error:
            if error.status_code != 404 or path.rstrip('/') not in _SPA_ROUTES:
                raise
            response = await super().get_response('index.html', scope)
            return _apply_static_cache_headers(response, 'index.html', True)


def mount_website(app: FastAPI, directory: Path):
    """A source-only checkout can run the API before the website has been built."""
    if (directory / 'index.html').is_file():
        app.mount('/', WebsiteFiles(directory=directory, html=True), name='website')
