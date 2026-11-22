import socket
from cuse.app import __main__ as m


class FakeApp:
    port = 0


def test_sticky_port_reused_then_falls_back(tmp_path, monkeypatch):
    served = []

    def serve(app, port):
        if port and port in busy:
            raise OSError("in use")
        app.port = port or 50123
        served.append(app.port)
        return object()

    busy = set()
    monkeypatch.setattr(m, "serve", serve)
    monkeypatch.setattr(m, "_port_free", lambda p: p not in busy)
    m.serve_sticky(FakeApp(), 0, tmp_path)
    assert (tmp_path / m.PORT_FILE).read_text() == "50123"
    (tmp_path / m.PORT_FILE).write_text("50200")
    m.serve_sticky(FakeApp(), 0, tmp_path)
    assert served[-1] == 50200
    busy.add(50200)
    m.serve_sticky(FakeApp(), 0, tmp_path)
    assert served[-1] == 50123


def test_port_free_sees_a_listener():
    s = socket.socket()
    s.bind(("127.0.0.1", 0)); s.listen()
    try:
        assert not m._port_free(s.getsockname()[1])
    finally:
        s.close()
