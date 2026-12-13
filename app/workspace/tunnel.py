"""Local TCP ports that lead into a sandbox (no LLM).

`local_port(pid, box, prof, port)` is a port on Loopsmith's own 127.0.0.1; a connection to it reaches `port` inside the
project's sandbox `box` of that profile, whatever address the app listens on there. Every connection gets a
`docker exec socat` of its own (sandbox.PortStream), so nothing is published and it does not matter how Docker's
networks are set up. The sandbox is looked up per connection: a port stays valid when the sandbox is thrown away and
made afresh. While nothing listens in the sandbox, a connection is closed without an answer.
"""
import socket
import threading

from . import sandbox

Key = tuple[str, str, str, int]  # project id, workspace, profile, port in the sandbox

_ports: dict[Key, int] = {}
_guard = threading.Lock()


def local_port(pid: str, box: str, prof: str, port: int) -> int:
    key = (pid, box, prof, port)
    with _guard:
        if key not in _ports:
            server = socket.create_server(("127.0.0.1", 0), backlog=64)
            _ports[key] = server.getsockname()[1]
            threading.Thread(target=_accept, args=(server, key), name=f"tunnel-{box}-{port}", daemon=True).start()
        return _ports[key]


def _accept(server: socket.socket, key: Key) -> None:
    while True:
        conn, _ = server.accept()
        threading.Thread(target=_serve, args=(conn, key), daemon=True).start()


def _serve(conn: socket.socket, key: Key) -> None:
    pid, box, prof, port = key
    with conn:
        try:
            stream = sandbox.PortStream(pid, box, prof, port)
        except Exception:  # no sandbox, or Docker unreachable: the caller sees a closed connection
            return
        try:
            threading.Thread(target=_upload, args=(conn, stream), daemon=True).start()
            while data := stream.read():
                conn.sendall(data)
        except OSError:  # either side went away
            pass
        finally:
            stream.close()
            try:
                conn.shutdown(socket.SHUT_RDWR)  # wakes _upload
            except OSError:
                pass


def _upload(conn: socket.socket, stream: sandbox.PortStream) -> None:
    try:
        while data := conn.recv(65536):
            stream.write(data)
    except OSError:
        pass
    stream.close()  # the browser is done: end the read in _serve
