"""The line between the core process and the window process.

The core listens on 127.0.0.1 (a free port) with a random key; the window process gets both in the
VANTAGE_LINK environment variable and connects. Anything without the key is refused (stdlib
multiprocessing.connection does the handshake). Requests are (name, args) tuples; each gets one reply:
("ok", value) or ("error", text). Nothing here is reachable from another PC.
"""
import os
import secrets
import threading
from multiprocessing.connection import Client, Listener

ENV = "VANTAGE_LINK"
ENV_PID = "VANTAGE_CORE_PID"


class Server:
    def __init__(self, handler):
        """handler(name, args) -> value; it runs on the connection's own thread."""
        self.handler = handler
        self.key = secrets.token_bytes(32)
        self.listener = Listener(("127.0.0.1", 0), authkey=self.key)
        self.port = self.listener.address[1]
        self._closed = False
        self._thread = threading.Thread(target=self._accept, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def env(self):
        """What the window process needs to connect."""
        return {ENV: f"{self.port}:{self.key.hex()}", ENV_PID: str(os.getpid())}

    def _accept(self):
        while not self._closed:
            try:
                conn = self.listener.accept()
            except Exception:  # a bad key (AuthenticationError), or closed
                if self._closed:
                    return
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            while True:
                try:
                    name, args = conn.recv()
                except (EOFError, OSError, ValueError, TypeError):
                    return
                try:
                    reply = ("ok", self.handler(name, tuple(args)))
                except Exception as e:
                    reply = ("error", f"{type(e).__name__}: {e}")
                try:
                    conn.send(reply)
                except OSError:
                    return

    def close(self):
        self._closed = True
        try:
            self.listener.close()
        except OSError:
            pass


class LinkError(Exception):
    pass


class ClientLink:
    """The window process's end. Thread safe: one request at a time."""

    def __init__(self, spec=None):
        spec = spec if spec is not None else os.environ.get(ENV, "")
        try:
            port, key = spec.split(":")
            self.conn = Client(("127.0.0.1", int(port)), authkey=bytes.fromhex(key))
        except Exception as e:
            raise LinkError(f"cannot reach the Vantage core ({type(e).__name__})") from None
        self._lock = threading.Lock()

    def call(self, name, *args):
        with self._lock:
            try:
                self.conn.send((name, args))
                status, value = self.conn.recv()
            except (EOFError, OSError) as e:
                raise LinkError(f"the Vantage core went away ({type(e).__name__})") from None
        if status != "ok":
            raise LinkError(value)
        return value

    def close(self):
        try:
            self.conn.close()
        except OSError:
            pass
