"""Deadline-bound, thread-owned WAAPI transport and explicit client shutdown."""

from __future__ import annotations

import math
import queue
import threading
import time
import uuid
from concurrent.futures import InvalidStateError
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .gateway_contracts import DEFAULT_TIMEOUT
from .gateway_errors import GatewaySubscriptionCleanupError, GatewayTimeoutError


TRANSPORT_CLEANUP_GRACE_SECONDS = 0.05
UNBOUNDED_TOPIC_CLEANUP_TIMEOUT_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class GatewayDeadline:
    """One monotonic wall-clock budget shared by the complete live command."""

    timeout: float
    started_at: float
    expires_at: float

    @classmethod
    def start(cls, timeout: float) -> "GatewayDeadline":
        started_at = time.monotonic()
        return cls(timeout=timeout, started_at=started_at, expires_at=started_at + timeout)

    @property
    def cleanup_expires_at(self) -> float:
        if math.isinf(self.expires_at):
            return time.monotonic() + UNBOUNDED_TOPIC_CLEANUP_TIMEOUT_SECONDS
        return self.expires_at + TRANSPORT_CLEANUP_GRACE_SECONDS

    def remaining(self, *, cleanup: bool = False) -> float:
        expires_at = self.cleanup_expires_at if cleanup else self.expires_at
        return max(0.0, expires_at - time.monotonic())

    def elapsed(self) -> float:
        return max(0.0, time.monotonic() - self.started_at)

    def timeout_error(
        self,
        phase: str,
        *,
        operation_timeout: float | None = None,
        cleanup_pending: bool = False,
        abort_requested: bool = False,
    ) -> GatewayTimeoutError:
        elapsed = self.elapsed()
        return GatewayTimeoutError(
            f"Gateway timed out after {elapsed:.3f}s during {phase}",
            phase=phase,
            configured_timeout=self.timeout,
            elapsed=elapsed,
            operation_timeout=operation_timeout,
            cleanup_pending=cleanup_pending,
            abort_requested=abort_requested,
        )

    def require_remaining(self, phase: str) -> float:
        remaining = self.remaining()
        if remaining <= 0:
            raise self.timeout_error(phase)
        return remaining


def _blocking_timeout(seconds: float) -> float | None:
    """Translate an internal unbounded deadline into Python's blocking API."""

    return None if math.isinf(seconds) else max(0.0, seconds)


@dataclass(frozen=True, slots=True)
class GatewayConnection:
    host: str
    port: int
    version_hint: str | None
    evidence_dir: Path | None
    timeout: float
    deadline: GatewayDeadline

    @property
    def url(self) -> str:
        return f"ws://{self.host}:{self.port}/waapi"


ClientFactory = Callable[[str], Any]


@dataclass(frozen=True, slots=True)
class _TransportRequest:
    request_id: str
    phase: str
    operation: str
    args: tuple[Any, ...]
    kwargs: Mapping[str, Any]
    response: queue.Queue[tuple[bool, Any]]
    expires_at: float
    cancelled: threading.Event


@dataclass(frozen=True, slots=True)
class _TransportSubscription:
    """Opaque reference to an EventHandler owned by the transport thread."""

    token: int


class GatewayTransport:
    """Own one WAAPI client and all of its operations on one caller thread.

    ``waapi-client`` stores an asyncio event loop on the client and mutates global
    txaio loop state. Creating or using clients from the dispatcher's short-lived
    timeout threads can therefore close a loop still referenced by another client.
    This transport serializes every synchronous client operation through one owner
    thread. Every request shares the gateway's monotonic deadline; an expired
    caller abandons its own response queue, so a late result can never satisfy a
    later request. The owner remains daemonized only for the unavoidable case of
    an injected third-party callable that neither returns nor exposes cancellation.
    """

    def __init__(
        self,
        url: str,
        client_factory: ClientFactory,
        *,
        deadline: GatewayDeadline | None = None,
    ) -> None:
        self.url = url
        self.client_factory = client_factory
        self.deadline = deadline or GatewayDeadline.start(DEFAULT_TIMEOUT)
        self._requests: queue.Queue[_TransportRequest] = queue.Queue()
        self._ready: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
        self._closed = threading.Event()
        self._abandoned = threading.Event()
        self._client: Any = None
        self._last_timeout: GatewayTimeoutError | None = None
        self._protected_provider_mode = False
        self._thread = threading.Thread(
            target=self._run,
            name=f"waapi-gateway-owner:{uuid.uuid4().hex[:8]}",
            daemon=True,
        )
        self._thread.start()
        ready_timeout = self.deadline.remaining()
        if math.isinf(ready_timeout):
            # No-timeout applies only to the established Topic wait. A stuck
            # client constructor must not turn connection setup into an
            # unbounded phase.
            ready_timeout = DEFAULT_TIMEOUT
        if ready_timeout <= 0:
            self._abandoned.set()
            self._closed.set()
            self._requests.put(self._close_request())
            error = self.deadline.timeout_error("transport.connect", cleanup_pending=True)
            self._last_timeout = error
            raise error
        try:
            ok, payload = self._ready.get(timeout=_blocking_timeout(ready_timeout))
        except queue.Empty as exc:
            self._abandoned.set()
            self._closed.set()
            self._requests.put(self._close_request())
            abort_requested = self._abort_pending_client()
            error = self.deadline.timeout_error(
                "transport.connect",
                cleanup_pending=self._thread.is_alive(),
                abort_requested=abort_requested,
            )
            self._last_timeout = error
            raise error from exc
        if not ok:
            raise payload

    def call(
        self,
        uri: str,
        args: Mapping[str, Any] | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> Any:
        return self._request("call", uri, args, options=options, phase=f"WAAPI call {uri}")

    def call_with_timeout(
        self,
        uri: str,
        args: Mapping[str, Any] | None = None,
        options: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        *,
        phase: str | None = None,
    ) -> Any:
        """Call without the dispatcher's extra helper thread.

        ``WwiseDispatcher`` feature-detects this method. The request gets the
        smaller of its local timeout and the end-to-end gateway deadline.
        """

        operation_timeout = self.deadline.remaining() if timeout is None else max(0.0, float(timeout))
        return self._request(
            "call",
            uri,
            args,
            options=options,
            phase=phase or f"WAAPI call {uri}",
            timeout=operation_timeout,
        )

    def subscribe(self, uri: str, callback: Any, options: Mapping[str, Any] | None = None) -> Any:
        setup_timeout = (
            DEFAULT_TIMEOUT if math.isinf(self.deadline.timeout) else None
        )
        return self._request(
            "subscribe",
            uri,
            callback,
            options=options,
            phase=f"WAAPI subscribe {uri}",
            timeout=setup_timeout,
        )

    def unsubscribe(self, subscription: Any) -> Any:
        return self._request("unsubscribe", subscription, phase="WAAPI unsubscribe", cleanup=True)

    def protect_provider_transport(self) -> None:
        """Keep provider/cleanup exceptions confidential for this connection."""
        self._protected_provider_mode = True

    def _protected_failure(self, exc: BaseException) -> BaseException:
        if not self._protected_provider_mode:
            return exc
        if isinstance(exc, KeyboardInterrupt):
            return KeyboardInterrupt()
        message = "Protected provider transport failed; native exception text is withheld"
        return TimeoutError(message) if isinstance(exc, TimeoutError) else RuntimeError(message)

    def close(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        request = self._close_request()
        self._requests.put(request)
        try:
            ok, payload = request.response.get(
                timeout=_blocking_timeout(self.deadline.remaining(cleanup=True))
            )
        except queue.Empty as exc:
            abort_requested = self._abort_pending_client()
            error = self._last_timeout or self.deadline.timeout_error(
                "transport.close",
                cleanup_pending=True,
                abort_requested=abort_requested,
            )
            error.mark_cleanup_pending(abort_requested=abort_requested)
            self._last_timeout = error
            raise error from exc
        self._thread.join(
            timeout=_blocking_timeout(self.deadline.remaining(cleanup=True))
        )
        if self._thread.is_alive():
            abort_requested = self._abort_pending_client()
            error = self._last_timeout or self.deadline.timeout_error(
                "transport.close",
                cleanup_pending=True,
                abort_requested=abort_requested,
            )
            error.mark_cleanup_pending(abort_requested=abort_requested)
            self._last_timeout = error
            raise error
        if self._last_timeout is not None:
            self._last_timeout.cleanup_pending = False
        if not ok:
            raise payload

    def _request(
        self,
        operation: str,
        *args: Any,
        phase: str,
        timeout: float | None = None,
        cleanup: bool = False,
        **kwargs: Any,
    ) -> Any:
        if self._closed.is_set():
            raise RuntimeError("WAAPI gateway transport is closed")
        now = time.monotonic()
        global_expires_at = self.deadline.cleanup_expires_at if cleanup else self.deadline.expires_at
        local_expires_at = global_expires_at if timeout is None else now + timeout
        expires_at = min(global_expires_at, local_expires_at)
        operation_timeout = max(0.0, expires_at - now)
        if operation_timeout <= 0:
            error = self.deadline.timeout_error(
                phase,
                operation_timeout=operation_timeout,
                cleanup_pending=self._thread.is_alive(),
            )
            self._last_timeout = error
            raise error
        response: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
        request = _TransportRequest(
            request_id=uuid.uuid4().hex,
            phase=phase,
            operation=operation,
            args=args,
            kwargs=kwargs,
            response=response,
            expires_at=expires_at,
            cancelled=threading.Event(),
        )
        self._requests.put(request)
        try:
            ok, payload = response.get(
                timeout=_blocking_timeout(
                    max(0.0, expires_at - time.monotonic())
                )
            )
        except queue.Empty as exc:
            request.cancelled.set()
            abort_requested = self._abort_pending_client()
            error = self.deadline.timeout_error(
                phase,
                operation_timeout=operation_timeout,
                cleanup_pending=self._thread.is_alive(),
                abort_requested=abort_requested,
            )
            self._last_timeout = error
            raise error from exc
        if ok:
            return payload
        raise payload

    def _close_request(self) -> _TransportRequest:
        return _TransportRequest(
            request_id=uuid.uuid4().hex,
            phase="transport.close",
            operation="close",
            args=(),
            kwargs={},
            response=queue.Queue(maxsize=1),
            expires_at=self.deadline.cleanup_expires_at,
            cancelled=threading.Event(),
        )

    def _abort_pending_client(self) -> bool:
        """Best-effort, non-blocking cancellation for the packaged waapi-client.

        waapi-client 0.8.x has no public RPC cancellation API. Stopping its
        private event loop closes the WAMP transport and releases the owner call;
        no arbitrary injected method is invoked because that could itself block.
        """

        client = self._client
        loop = getattr(client, "_loop", None)
        call_soon_threadsafe = getattr(loop, "call_soon_threadsafe", None)
        stop = getattr(loop, "stop", None)
        if not callable(call_soon_threadsafe) or not callable(stop):
            return False
        try:
            call_soon_threadsafe(stop)
        except BaseException:  # noqa: BLE001 - abort must never mask the timeout
            return False
        return True

    @staticmethod
    def _deliver(request: _TransportRequest, payload: tuple[bool, Any]) -> None:
        # ``Queue.get(timeout=...)`` is permitted to return an item that was
        # published after its timeout when the waiting thread was not scheduled
        # promptly.  Enforce the request's monotonic deadline on the producer
        # side as well, so an overloaded host cannot turn a late WAAPI result
        # into an apparent in-budget success.
        if request.cancelled.is_set() or (
            request.operation != "close"
            and time.monotonic() >= request.expires_at
        ):
            request.cancelled.set()
            return
        try:
            request.response.put_nowait(payload)
        except queue.Full:
            return

    def _run(self) -> None:
        try:
            client = self.client_factory(self.url)
        except BaseException as exc:  # noqa: BLE001 - re-raised on the creating thread
            if not self._abandoned.is_set():
                self._ready.put((False, exc))
            return
        self._client = client
        subscriptions: dict[int, Any] = {}
        next_subscription_token = 1
        if self._abandoned.is_set():
            _close_transport_client(client, subscriptions)
            return
        self._ready.put((True, None))
        while True:
            request = self._requests.get()
            if request.operation != "close" and (
                request.cancelled.is_set() or time.monotonic() >= request.expires_at
            ):
                continue
            try:
                if request.operation == "close":
                    outcome = _close_transport_client(client, subscriptions)
                    if not outcome[0]:
                        outcome = (False, self._protected_failure(outcome[1]))
                    self._deliver(request, outcome)
                    return
                if request.operation == "call":
                    uri, args = request.args
                    options = request.kwargs.get("options")
                    if args is None and options is None:
                        result = client.call(uri)
                    elif options is None:
                        result = client.call(uri, args)
                    elif args is None:
                        result = client.call(uri, options=options)
                    else:
                        result = client.call(uri, args, options=options)
                elif request.operation == "subscribe":
                    uri, callback = request.args
                    options = request.kwargs.get("options")
                    result = client.subscribe(uri, callback) if options is None else client.subscribe(uri, callback, options)
                    if result is not None:
                        token = next_subscription_token
                        next_subscription_token += 1
                        subscriptions[token] = result
                        result = _TransportSubscription(token)
                elif request.operation == "unsubscribe":
                    (subscription,) = request.args
                    if not isinstance(subscription, _TransportSubscription):
                        raise TypeError("GatewayTransport.unsubscribe requires an opaque transport subscription")
                    handler = subscriptions.get(subscription.token)
                    if handler is None:
                        result = False
                    else:
                        result = _unsubscribe_event_handler(client, handler) is True
                        if result:
                            subscriptions.pop(subscription.token, None)
                else:
                    method = getattr(client, request.operation)
                    result = method(*request.args, **dict(request.kwargs))
                self._deliver(request, (True, result))
            except BaseException as exc:  # noqa: BLE001 - transferred to the requesting thread
                self._deliver(request, (False, self._protected_failure(exc)))


def _close_transport_client(client: Any, subscriptions: dict[int, Any]) -> tuple[bool, Any]:
    """Clean one owner-thread client and preserve the first cleanup failure."""

    cleanup_error: BaseException | None = None
    for token, handler in tuple(subscriptions.items()):
        try:
            succeeded = _unsubscribe_event_handler(client, handler) is True
        except BaseException as exc:  # noqa: BLE001 - transferred to the closing thread
            if cleanup_error is None:
                cleanup_error = exc
        else:
            if not succeeded and cleanup_error is None:
                cleanup_error = GatewaySubscriptionCleanupError(
                    token,
                    reason="unsubscribe_returned_false",
                )
            if succeeded:
                subscriptions.pop(token, None)
    try:
        disconnect = getattr(client, "disconnect", None)
        result = disconnect() if callable(disconnect) else None
    except BaseException as exc:  # noqa: BLE001 - transferred to the closing thread
        if cleanup_error is None:
            cleanup_error = exc
        result = None
    return cleanup_error is None, result if cleanup_error is None else cleanup_error


def _unsubscribe_event_handler(client: Any, handler: Any) -> Any:
    """Unsubscribe one raw handler while executing on the transport owner thread."""

    unsubscribe = getattr(handler, "unsubscribe", None)
    if callable(unsubscribe):
        return unsubscribe()
    client_unsubscribe = getattr(client, "unsubscribe", None)
    if callable(client_unsubscribe):
        return client_unsubscribe(handler)
    raise RuntimeError("WAAPI subscription handler cannot be unsubscribed")


def _stabilize_waapi_client_shutdown(client: Any) -> Any:
    """Suppress only waapi-client's duplicate completion during disconnect."""

    decoupler = getattr(client, "_decoupler", None)
    original = getattr(decoupler, "unblock_caller", None)
    marker = "_waapi_skill_shutdown_stabilized"
    if not callable(original) or bool(getattr(decoupler, marker, False)):
        return client

    def safe_unblock_caller() -> Any:
        future = getattr(decoupler, "_future", None)
        done = getattr(future, "done", None)
        if callable(done) and done():
            return None
        try:
            return original()
        except InvalidStateError:
            current = getattr(decoupler, "_future", None)
            current_done = getattr(current, "done", None)
            if current is future and callable(current_done) and current_done():
                return None
            raise

    setattr(decoupler, "unblock_caller", safe_unblock_caller)
    setattr(decoupler, marker, True)
    return client


def default_client_factory(url: str) -> Any:
    from waapi import WaapiClient  # type: ignore[import-not-found]  # noqa: PLC0415

    # Structured dispatcher errors are more reliable than waapi-client's default
    # behavior of logging failures to stderr and returning ``None`` as success data.
    client = WaapiClient(url=url, allow_exception=True)
    return _stabilize_waapi_client_shutdown(client)
