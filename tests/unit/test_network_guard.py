"""Checks for the test-suite network guard in tests/conftest.py."""

import socket

import pytest

from tests.conftest import NetworkBlocked


def test_guard_blocks_other_hosts(network_guard):
    """A socket to a host other than 127.0.0.1 is refused (Requirement 37.4)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlocked):
            sock.connect(("192.0.2.1", 80))
    with pytest.raises(NetworkBlocked):
        socket.getaddrinfo("example.com", 80)
    assert len(network_guard) == 2
    network_guard.clear()


def test_guard_allows_loopback():
    """A socket to 127.0.0.1 connects (Requirement 37.4)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=5) as client:
            accepted, _ = server.accept()
            accepted.close()
            assert client.getpeername()[0] == "127.0.0.1"
