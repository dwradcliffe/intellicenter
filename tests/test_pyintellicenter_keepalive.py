"""Tests for the vendored pyintellicenter connection keepalive.

These run the real ICProtocol/ModelController/ConnectionHandler against an
in-memory fake IntelliCenter (no sockets), with the keepalive timings shrunk.
"""

import asyncio
import json

import pytest

from custom_components.intellicenter.pyintellicenter import (
    ConnectionHandler,
    ModelController,
    PoolModel,
)
from custom_components.intellicenter.pyintellicenter.protocol import ICProtocol

SYSTEM_PARAMS = {
    "PROPNAME": "Test Pool",
    "VER": "1.064",
    "MODE": "ENGLISH",
    "SNAME": "x",
}


class FakeIntelliCenter:
    """A minimal IntelliCenter that answers the requests the controller makes."""

    def __init__(self):
        self.requests = []
        self.connections = 0
        # when True, requests are accepted but never answered and the connection
        # is never closed, which is what a half-open TCP connection looks like
        self.silent = False

    def keepalive_requests(self):
        return [
            r
            for r in self.requests
            if r.get("command") == "GetParamList"
            and r["objectList"][0]["keys"] == ["MODE"]
        ]

    def answer(self, request):
        answer = {
            "command": "SendParamList",
            "messageID": request["messageID"],
            "response": "200",
            "objectList": [],
        }
        if request.get("condition") == "OBJTYP=SYSTEM":
            answer["objectList"] = [{"objnam": "_5451", "params": SYSTEM_PARAMS}]
        return answer


class FakeTransport(asyncio.Transport):
    """Delivers each request to the fake IntelliCenter and its answer back."""

    def __init__(self, server, protocol):
        super().__init__()
        self._server = server
        self._protocol = protocol
        self._closed = False

    def write(self, data):
        # the protocol writes one JSON request per call, without a delimiter
        request = json.loads(data.decode())
        self._server.requests.append(request)
        if not self._server.silent and not self._closed:
            reply = (json.dumps(self._server.answer(request)) + "\r\n").encode()
            asyncio.get_running_loop().call_soon(self._deliver, reply)

    def _deliver(self, reply):
        if not self._closed:
            self._protocol.data_received(reply)

    def close(self):
        self.abort()

    def abort(self):
        if not self._closed:
            self._closed = True
            asyncio.get_running_loop().call_soon(self._protocol.connection_lost, None)

    def is_closing(self):
        return self._closed


class FakeLoop:
    """Stands in for the event loop the controller uses to open connections."""

    def __init__(self, server):
        self._server = server

    async def create_connection(self, protocol_factory, host, port):
        protocol = protocol_factory()
        transport = FakeTransport(self._server, protocol)
        self._server.connections += 1
        protocol.connection_made(transport)
        return transport, protocol


class RecordingHandler(ConnectionHandler):
    """A ConnectionHandler that records its lifecycle callbacks."""

    def __init__(self, controller):
        super().__init__(controller, timeBetweenReconnects=1)
        self.events = []

    def started(self, controller):
        self.events.append("started")

    def disconnected(self, controller, exc):
        self.events.append("disconnected")

    def reconnected(self, controller):
        self.events.append("reconnected")


@pytest.fixture
def fast_keepalive(monkeypatch):
    monkeypatch.setattr(ICProtocol, "KEEPALIVE_INTERVAL", 0.2)
    monkeypatch.setattr(ICProtocol, "KEEPALIVE_TIMEOUT", 0.2)


async def _wait_for(predicate, timeout=5.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.02)


async def _connect(server):
    controller = ModelController("pool", PoolModel(), loop=FakeLoop(server))
    handler = RecordingHandler(controller)
    await handler.start()
    await _wait_for(lambda: "started" in handler.events)
    return controller, handler


async def _stop(handler):
    handler.stop()
    # let connection_lost run so no task outlives the test
    await asyncio.sleep(0.05)


async def test_idle_connection_is_probed_and_stays_open(fast_keepalive):
    server = FakeIntelliCenter()
    controller, handler = await _connect(server)

    await asyncio.sleep(1.0)

    assert len(server.keepalive_requests()) >= 2
    assert handler.events == ["started"]
    assert controller._transport is not None
    await _stop(handler)


async def test_silent_connection_is_aborted_and_reconnected(fast_keepalive):
    server = FakeIntelliCenter()
    controller, handler = await _connect(server)

    server.silent = True
    await _wait_for(lambda: "disconnected" in handler.events)
    assert server.keepalive_requests(), "expected a probe before giving up"

    server.silent = False
    await _wait_for(lambda: "reconnected" in handler.events)
    assert server.connections == 2
    assert handler.events == ["started", "disconnected", "reconnected"]
    await _stop(handler)


async def test_no_probe_while_data_is_flowing(fast_keepalive):
    server = FakeIntelliCenter()
    controller, handler = await _connect(server)
    protocol = controller._protocol

    for _ in range(25):
        protocol.data_received(
            b'{"command":"NotifyList","messageID":"x","objectList":[]}\r\n'
        )
        await asyncio.sleep(0.04)

    assert server.keepalive_requests() == []
    assert handler.events == ["started"]
    await _stop(handler)


async def test_keepalive_task_is_cancelled_on_disconnect(fast_keepalive):
    server = FakeIntelliCenter()
    controller, handler = await _connect(server)
    task = controller._protocol._keepalive_task

    await _stop(handler)

    assert task.done()
