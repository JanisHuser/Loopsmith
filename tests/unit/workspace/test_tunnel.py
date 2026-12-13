import queue
import socket

import pytest

from app.workspace import sandbox, tunnel


class Echo:
    """Stands in for sandbox.PortStream: sends back what it gets."""

    def __init__(self, pid, box="", prof="dev", port=0):
        self.q: queue.Queue = queue.Queue()
        self.q.put(f"{pid}/{box}:{port} ".encode())

    def read(self):
        return self.q.get(timeout=5)

    def write(self, data):
        self.q.put(data)

    def close(self):
        self.q.put(b"")


@pytest.fixture(autouse=True)
def no_ports():
    tunnel._ports.clear()


def test_a_local_port_leads_to_the_port_in_the_sandbox(monkeypatch):
    monkeypatch.setattr(sandbox, "PortStream", Echo)
    port = tunnel.local_port("p1", "demo", "dev", 8000)
    assert tunnel.local_port("p1", "demo", "dev", 8000) == port != tunnel.local_port("p1", "demo", "dev", 3000)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        f = s.makefile("rb")
        assert f.read(13) == b"p1/demo:8000 "
        s.sendall(b"ping")
        assert f.read(4) == b"ping"


def test_without_a_sandbox_the_connection_is_closed(monkeypatch):
    def missing(*_, **__):
        raise sandbox.SandboxError("sandbox not started")
    monkeypatch.setattr(sandbox, "PortStream", missing)
    with socket.create_connection(("127.0.0.1", tunnel.local_port("p1", "demo", "dev", 8000)), timeout=5) as s:
        assert s.recv(10) == b""
