"""The app server stops by itself once the app's tab has said goodbye (or stopped pinging)."""
import socket
import threading
import time
import urllib.request

from geooperate import cli


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_server_stops_after_the_tab_closes(monkeypatch):
    monkeypatch.setattr(cli, "BYE_GRACE_S", 1.0)
    port = _free_port()
    t = threading.Thread(target=cli._serve, args=(port,), kwargs={"no_browser": True}, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            assert urllib.request.urlopen(f"{base}/__alive").status == 204
            break
        except OSError:
            time.sleep(0.1)
    time.sleep(1.5)
    assert t.is_alive()                                    # a tab is open: keeps serving
    urllib.request.urlopen(urllib.request.Request(f"{base}/__bye", data=b"", method="POST"))
    t.join(timeout=6)
    assert not t.is_alive()                                # tab closed: stopped by itself


def test_server_waits_for_the_first_tab():
    port = _free_port()
    t = threading.Thread(target=cli._serve, args=(port,), kwargs={"no_browser": True}, daemon=True)
    t.start()
    time.sleep(2.5)
    assert t.is_alive()
