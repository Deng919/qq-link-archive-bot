import json

import pytest


def make_service(tmp_path):
    from qq_link_archive import ArchiveService, Store
    store = Store(tmp_path / 'archive.sqlite')
    return store, ArchiveService(store)


def test_archive_survives_restart_and_preserves_signed_query(tmp_path):
    from qq_link_archive import Store
    store, service = make_service(tmp_path)
    result = service.ingest('alice', 'm1', '留着读 https://Example.COM/a?b=2&a=1&sig=x%2Fy#part')
    assert result.items[0]['url'] == 'https://example.com/a?b=2&a=1&sig=x%2Fy#part'
    reopened = Store(tmp_path / 'archive.sqlite')
    item = reopened.get('alice', result.items[0]['id'])
    assert item['status'] == 'pending'
    assert item['original_url'].endswith('#part')
    assert item['notes'] == ['留着读']


def test_duplicate_message_is_idempotent_but_new_source_keeps_note(tmp_path):
    store, service = make_service(tmp_path)
    first = service.ingest('alice', 'm1', '备注一 https://example.com/a')
    replay = service.ingest('alice', 'm1', '备注一 https://example.com/a')
    second = service.ingest('alice', 'm2', '备注二 https://example.com/a')
    assert replay.duplicate is True
    assert first.items[0]['id'] == second.items[0]['id']
    assert len(store.list('alice')) == 1
    assert store.get('alice', first.items[0]['id'])['notes'] == ['备注一', '备注二']


def test_user_isolation_search_and_export(tmp_path):
    store, service = make_service(tmp_path)
    alice = service.ingest('alice', 'm1', '量子资料 https://example.com/a').items[0]
    service.ingest('bob', 'm1', '秘密 https://example.com/a')
    assert store.get('bob', alice['id']) is None
    assert len(store.list('alice')) == 1
    assert len(store.search('alice', '量子')) == 1
    assert store.search('alice', '秘密') == []
    assert len([json.loads(line) for line in store.export('alice').splitlines()]) == 1


def test_chinese_punctuation_multilink_and_limit_are_atomic(tmp_path):
    store, service = make_service(tmp_path)
    result = service.ingest('alice', 'm1', '看这两个：https://example.com/a，https://example.org/b。')
    assert [r['url'] for r in result.items] == ['https://example.com/a', 'https://example.org/b']
    with pytest.raises(ValueError, match='5'):
        service.ingest('alice', 'm2', ' '.join(f'https://example.com/{n}' for n in range(6)))
    assert len(store.list('alice')) == 2


def test_canonicalization_keeps_meaningful_parentheses_query_and_ports(tmp_path):
    from qq_link_archive.urls import normalize_url, extract_urls
    assert normalize_url('HTTPS://EXAMPLE.COM:443/a?q=x+z&b=&a=1&a=2#x') == 'https://example.com/a?q=x+z&b=&a=1&a=2#x'
    assert extract_urls('读 (https://example.com/a_(b))。')[0] == 'https://example.com/a_(b)'
    assert normalize_url('https://example.com') == 'https://example.com/'
    assert normalize_url('http://example.com:8080/x') == 'http://example.com:8080/x'


def test_empty_or_oversized_message_does_not_write(tmp_path):
    store, service = make_service(tmp_path)
    with pytest.raises(ValueError):
        service.ingest('alice', 'm1', '没有网址')
    with pytest.raises(ValueError):
        service.ingest('alice', 'm2', 'x' * 12001 + ' https://example.com')
    assert store.list('alice') == []
