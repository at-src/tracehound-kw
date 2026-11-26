"""Shared test setup: no test may reach any host other than 127.0.0.1."""

from __future__ import annotations

import socket

import pytest

ALLOWED_HOST = "127.0.0.1"
_LOOKUP_NAMES = {ALLOWED_HOST, "localhost"}


class NetworkBlocked(RuntimeError):
    """Raised when a test tries to reach a host other than 127.0.0.1.

    Not an OSError, so code that handles connection errors does not swallow it.
    """


def _host_of(address: object) -> object:
    if isinstance(address, tuple) and address:
        return address[0]
    return address


@pytest.fixture(autouse=True)
def network_guard(monkeypatch: pytest.MonkeyPatch):
    """Block sockets to any host other than 127.0.0.1 and fail the test that tried.

    Yields the list of blocked attempts. A test that checks the guard itself may
    clear the list once it has asserted on it.
    """
    blocked: list[str] = []

    def refuse(what: str, target: object) -> None:
        message = f"test tried to {what} {target!r}; only {ALLOWED_HOST} is allowed"
        blocked.append(message)
        raise NetworkBlocked(message)

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_sendto = socket.socket.sendto
    real_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        if _host_of(address) != ALLOWED_HOST:
            refuse("connect to", address)
        return real_connect(self, address)

    def connect_ex(self, address):
        if _host_of(address) != ALLOWED_HOST:
            refuse("connect to", address)
        return real_connect_ex(self, address)

    def sendto(self, data, *args):
        address = args[-1]
        if _host_of(address) != ALLOWED_HOST:
            refuse("send to", address)
        return real_sendto(self, data, *args)

    def getaddrinfo(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        if name not in _LOOKUP_NAMES:
            refuse("look up", host)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", sendto)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    yield blocked

    if blocked:
        pytest.fail("network access outside 127.0.0.1:\n" + "\n".join(blocked), pytrace=False)


FAKE_ADAPTER_ENTRY_POINT = "tests.fakes.adapter:FakeAdapter"


@pytest.fixture
def fake_adapter(monkeypatch: pytest.MonkeyPatch):
    """Register the fake adapter, alone, as the process's adapter registry for one test.

    The registry is built through the real loader and registration checks from
    a test-only entry point named ``fake``; no entry point is added to
    ``pyproject.toml``. Yields the registered ``FakeAdapter`` instance, whose
    records the test may load. The registry is reset before and after.
    """
    import importlib.metadata  # noqa: PLC0415

    from tracehound.adapters import registry  # noqa: PLC0415

    registry.reset_registry()
    point = importlib.metadata.EntryPoint(name="fake", value=FAKE_ADAPTER_ENTRY_POINT,
                                          group=registry.ENTRY_POINT_GROUP)
    loaded = registry.load_registry([point])
    if loaded.rejected:
        pytest.fail(f"the fake adapter failed registration: {loaded.rejected['fake'].problems}", pytrace=False)
    monkeypatch.setattr(registry, "_current", loaded)
    yield loaded.adapters["fake"]
    registry.reset_registry()
