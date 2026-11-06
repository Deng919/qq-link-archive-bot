from dataclasses import replace
import pytest

from qq_relay.config import Settings
from qq_relay.service import Relay
from qq_relay.store import Store,RelayError


def test_relay_stream_identity_survives_restart_and_changes_for_new_database(tmp_path):
    first=Store(tmp_path/'first.sqlite').status()
    restarted=Store(tmp_path/'first.sqlite').status()
    different=Store(tmp_path/'new.sqlite').status()
    assert isinstance(first.get('stream_id'),str) and len(first['stream_id'])==32
    assert restarted['stream_id']==first['stream_id']
    assert different['stream_id']!=first['stream_id']


def test_relay_rejects_wrong_stream_before_resolving_reply_or_idempotency(tmp_path):
    relay=Relay(Settings(tmp_path,'bot','secret'),None)
    with pytest.raises(RelayError) as error:
        relay.send({'type':'text','reply_to':1,'content':'private','stream_id':'old-source'},'same-key')
    assert error.value.code=='relay_stream_changed' and error.value.status==409
