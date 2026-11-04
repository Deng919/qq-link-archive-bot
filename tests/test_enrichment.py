import json
import socket

import httpx
import pytest


@pytest.mark.parametrize('url', ['http://127.0.0.1/a', 'http://[::1]/', 'http://169.254.169.254/', 'http://10.0.0.1/', 'file:///etc/passwd', 'https://user:pass@example.com/', 'http://example.com:8080/'])
def test_downloader_rejects_unsafe_destinations_before_connect(url, monkeypatch):
    from qq_link_archive.fetch import resolve_public, FetchError
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 80))])
    with pytest.raises(FetchError):
        resolve_public(url)


def test_redirect_to_private_network_is_not_followed(monkeypatch):
    from qq_link_archive import fetch
    calls = []
    monkeypatch.setattr(socket, 'getaddrinfo', lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34' if host == 'example.com' else '127.0.0.1', 443))])
    def request(url, address, deadline):
        calls.append((url, address))
        return fetch.RawPage(302, {'location': 'http://localhost/admin'}, b'')
    monkeypatch.setattr(fetch, '_request', request)
    with pytest.raises(fetch.FetchError):
        fetch.fetch_page('https://example.com/a')
    assert calls == [('https://example.com/a', '93.184.216.34')]


def test_html_extraction_is_bounded_and_ignores_scripts(monkeypatch):
    from qq_link_archive import fetch
    monkeypatch.setattr(fetch, 'resolve_public', lambda url: '93.184.216.34')
    monkeypatch.setattr(fetch, '_request', lambda *a: fetch.RawPage(200, {'content-type': 'text/html; charset=utf-8'}, '<title>测试标题</title><script>secret-script</script><p>正文内容</p>'.encode()))
    page = fetch.fetch_page('https://example.com/')
    assert page.title == '测试标题'
    assert '正文内容' in page.text
    assert 'secret-script' not in page.text


def test_large_or_nontext_response_not_accepted(monkeypatch):
    from qq_link_archive import fetch
    monkeypatch.setattr(fetch, 'resolve_public', lambda url: '93.184.216.34')
    for headers, body in [({'content-type': 'text/html'}, b'x' * (1024 * 1024 + 1)), ({'content-type': 'application/pdf'}, b'%PDF')]:
        monkeypatch.setattr(fetch, '_request', lambda *a: fetch.RawPage(200, headers, body))
        with pytest.raises(fetch.FetchError):
            fetch.fetch_page('https://example.com/')


def test_fetch_failure_keeps_archive_and_can_retry(tmp_path):
    from qq_link_archive import ArchiveService, Store
    store = Store(tmp_path / 'links.sqlite')
    def broken(url):
        raise TimeoutError('private diagnostic content')
    service = ArchiveService(store, fetcher=broken)
    item = service.ingest('alice', 'm1', 'https://example.com/a').items[0]
    assert service.enrich_pending('alice') == 1
    failed = store.get('alice', item['id'])
    assert failed['url'] == 'https://example.com/a'
    assert failed['status'] == 'failed'
    assert 'private diagnostic' not in failed['error']
    assert store.retry('alice') == 1
    assert store.get('alice', item['id'])['status'] == 'pending'


def test_ai_schema_failure_preserves_page_title(tmp_path):
    from qq_link_archive import ArchiveService, Store
    from qq_link_archive.fetch import Page
    store = Store(tmp_path / 'links.sqlite')
    class BadAI:
        def enrich(self, title, text):
            raise ValueError('invalid model output')
    service = ArchiveService(store, fetcher=lambda u: Page('有用的文章', '正文', u), ai=BadAI())
    item = service.ingest('alice', 'm1', 'https://example.com/').items[0]
    service.enrich_pending('alice')
    result = store.get('alice', item['id'])
    assert result['title'] == '有用的文章'
    assert result['status'] == 'failed'
    assert result['tags'] == []


@pytest.mark.parametrize('payload', [{'summary': ['wrong'], 'tags': []}, {'summary': 'ok', 'tags': ['x'] * 9}, {'summary': 'x' * 801, 'tags': []}, {'summary': 'ok', 'tags': 'wrong'}])
def test_ai_rejects_invalid_structures(payload):
    from qq_link_archive.ai import AIEnricher
    def reply(request):
        assert str(request.url) == 'http://127.0.0.1:8899/v1/chat/completions'
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(payload)}}]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        ai = AIEnricher('http://127.0.0.1:8899/v1', 'configured-model', client=client)
        with pytest.raises(ValueError):
            ai.enrich('标题', '正文')


def test_ai_uses_configured_model_and_returns_valid_data():
    from qq_link_archive.ai import AIEnricher
    def reply(request):
        data = json.loads(request.content)
        assert data['model'] == 'cockpit-model'
        assert '正文' in data['messages'][1]['content']
        return httpx.Response(200, json={'choices': [{'message': {'content': '{"summary":"摘要","tags":["技术"]}'}}]})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        ai = AIEnricher('http://127.0.0.1:8899/v1', 'cockpit-model', client=client)
        assert ai.enrich('标题', '正文') == {'summary': '摘要', 'tags': ['技术']}
