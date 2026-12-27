"""A pending DevTools answer may arrive late. Never send more input after Stop."""
import threading

import pytest


def test_stop_interrupts_pending_browser_reply_and_blocks_next_send():
    import itertools
    from agent.web.cdp import CDP, cancellable
    stop = threading.Event()
    sent = []

    class Socket:
        def send(self, data):
            sent.append(data)

        def recv(self, timeout):
            assert timeout <= .1
            stop.set()
            raise TimeoutError

    link = CDP.__new__(CDP)
    link.ids, link.ws = itertools.count(), Socket()
    with cancellable(stop.is_set):
        with pytest.raises(InterruptedError):
            link.call("Input.dispatchKeyEvent")
        with pytest.raises(InterruptedError):
            link.call("Input.dispatchKeyEvent")
    assert len(sent) == 1


def test_websocket_lifetime_is_owned_by_its_context(monkeypatch):
    from contextlib import contextmanager
    from agent.web import cdp
    closed = []

    @contextmanager
    def connect(*args, **kwargs):
        try:
            yield object()
        finally:
            closed.append(True)

    monkeypatch.setattr(cdp, "connect", connect)
    link = cdp.CDP("ws://local.invalid")
    assert not closed
    link.close()
    link.close()
    assert closed == [True]
