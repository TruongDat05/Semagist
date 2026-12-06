from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.app.web import mount_website


def test_standalone_site_preserves_deep_links_assets_and_api_contract(tmp_path):
    (tmp_path / 'index.html').write_text('<h1>Semagist</h1>')
    (tmp_path / 'assets').mkdir()
    (tmp_path / 'assets' / 'app.js').write_text('window.semagist = true;')
    app = FastAPI()
    @app.get('/api/v1/health')
    def health(): return {'status': 'ok'}
    mount_website(app, tmp_path)
    with TestClient(app) as client:
        for route in ('/', '/workspace?paper=1706.03762v7&chat=owned', '/workspace/', '/admin'):
            assert client.get(route).text == '<h1>Semagist</h1>'
        assert client.get('/assets/app.js').text == 'window.semagist = true;'
        assert client.get('/assets/missing.js').status_code == 404
        assert client.get('/api/v1/missing').status_code == 404
        assert client.get('/api/v1/health').json() == {'status': 'ok'}
        assert client.get('/unrelated').status_code == 404


def test_api_can_start_without_a_website_build(tmp_path):
    app = FastAPI()
    mount_website(app, tmp_path / 'missing')
    assert not app.routes[-1].name == 'website'
