"""Wire behavior, typed operation mapping and controlled client failures."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

import httpx
import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from tasklease.client import Client
from tasklease.errors import (
    API_ERRORS,
    APIError,
    Empty,
    Invalid,
    ProtocolError,
    TransportError,
    WaitUnsupported,
)
from tasklease.generated import protocol as p

SCHEMA = Path(__file__).resolve().parents[2] / "schema"
TOKEN = "tl_test-secret"
type Schema = bool | Mapping[str, object]

# The casts adapt corpus objects to the generated request DTOs. Calling every
# public method separately also checks their declared request/response API.
CALLS: dict[str, Callable[[Client, dict[str, object]], object]] = {
    "create": lambda c, r: c.create(cast(p.CreateRequest, r)),
    "own": lambda c, r: c.own(cast(p.OwnRequest, r)),
    "renew": lambda c, r: c.renew(cast(p.RenewRequest, r)),
    "read": lambda c, r: c.read(cast(p.ReadRequest, r)),
    "delete": lambda c, r: c.delete(cast(p.DeleteRequest, r)),
    "cancel": lambda c, r: c.cancel(cast(p.CancelRequest, r)),
    "consume": lambda c, r: c.consume(cast(p.ConsumeRequest, r)),
    "topics.list": lambda c, r: c.topics_list(cast(p.TopicsListRequest, r)),
    "tasks.list": lambda c, r: c.tasks_list(cast(p.TasksListRequest, r)),
    "topic.pollers": lambda c, r: c.topic_pollers(cast(p.TopicPollersRequest, r)),
    "topic.declare": lambda c, r: c.topic_declare(cast(p.TopicDeclareRequest, r)),
    "blob.put_url": lambda c, r: c.blob_put_url(cast(p.BlobPutUrlRequest, r)),
    "blob.get_url": lambda c, r: c.blob_get_url(cast(p.BlobGetUrlRequest, r)),
    "identity.add": lambda c, r: c.identity_add(cast(p.IdentityAddRequest, r)),
    "identity.update": lambda c, r: c.identity_update(cast(p.IdentityUpdateRequest, r)),
    "identity.revoke": lambda c, r: c.identity_revoke(cast(p.IdentityRevokeRequest, r)),
    "identity.rotate": lambda c, r: c.identity_rotate(cast(p.IdentityRotateRequest, r)),
    "identity.list": lambda c, r: c.identity_list(cast(p.IdentityListRequest, r)),
    "identity.whoami": lambda c, r: c.identity_whoami(cast(p.IdentityWhoamiRequest, r)),
    "monitor.snapshot": lambda c, r: c.monitor_snapshot(
        cast(p.MonitorSnapshotRequest, r)
    ),
}


def read_object(path: Path) -> dict[str, object]:
    result: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(result, dict)
    return cast(dict[str, object], result)


def example(operation: str, kind: str) -> dict[str, object]:
    body = read_object(SCHEMA / "examples" / operation / "valid" / f"{kind}.json")[
        "body"
    ]
    assert isinstance(body, dict)
    return cast(dict[str, object], body)


@pytest.mark.parametrize(
    "operation", ["own", "renew", "read", "tasks.list", "monitor.snapshot"]
)
@pytest.mark.parametrize("origin", [None, "", "not-a-task-id", 123])
def test_task_responses_require_a_valid_server_origin(
    operation: str, origin: object
) -> None:
    response = example(operation, "response")
    if operation == "tasks.list":
        tasks = cast(list[dict[str, object]], response["tasks"])
        task = tasks[0]
    elif operation == "monitor.snapshot":
        topics = cast(list[dict[str, object]], response["topics"])
        task = cast(list[dict[str, object]], topics[0]["tasks"])[0]
    else:
        task = cast(dict[str, object], response["task"])
    if origin is None:
        task.pop("origin_id")
    else:
        task["origin_id"] = origin
    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=response)
        ),
    ) as client:
        with pytest.raises(ProtocolError, match="origin_id.*0.5.0"):
            CALLS[operation](client, example(operation, "request"))


def test_create_rejects_a_noncanonical_task_id() -> None:
    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"ok": True, "id": "invalid-id"})
        ),
    ) as client:
        with pytest.raises(ProtocolError, match="invalid task ID"):
            client.create({"domain": "acme/project", "topic": "work", "data": {}})


@pytest.fixture(scope="module")
def registry() -> Registry[Schema]:
    resources: list[tuple[str, Resource[Schema]]] = []
    for path in [SCHEMA / "common.json", *sorted((SCHEMA / "ops").glob("*.json"))]:
        schema = read_object(path)
        identifier = schema["$id"]
        assert isinstance(identifier, str)
        resources.append((identifier, Resource.from_contents(schema)))
    return Registry[Schema]().with_resources(resources)


@pytest.mark.parametrize("operation", sorted(CALLS))
def test_every_operation_uses_its_wire_name_and_full_typed_response(
    operation: str, registry: Registry[Schema]
) -> None:
    request_body = example(operation, "request")
    response_body = example(operation, "response")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert request.url == f"https://tasks.example/v1/{operation}"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["X-Worker"] == "test-worker"
        assert request.headers["Content-Type"] == "application/json"
        assert json.loads(request.content) == request_body
        return httpx.Response(200, json=response_body)

    with Client(
        "https://tasks.example/",
        TOKEN,
        "test-worker",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = CALLS[operation](client, request_body)
    assert result == response_body
    identifier = read_object(SCHEMA / "ops" / f"{operation}.json")["$id"]
    assert isinstance(identifier, str)
    Draft202012Validator(
        {"$ref": f"{identifier}#/$defs/Response"}, registry=registry
    ).validate(result)
    assert len(requests) == 1


def test_version_is_an_unauthenticated_get(registry: Registry[Schema]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/version"
        assert "authorization" not in request.headers
        assert "x-worker" not in request.headers
        assert not request.content
        return httpx.Response(200, json=example("version", "response"))

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        result = c.version()
    identifier = read_object(SCHEMA / "ops" / "version.json")["$id"]
    assert isinstance(identifier, str)
    Draft202012Validator(
        {"$ref": f"{identifier}#/$defs/Response"}, registry=registry
    ).validate(result)


@pytest.mark.parametrize("error_type", list(API_ERRORS.values()), ids=list(API_ERRORS))
def test_error_codes_have_distinct_exceptions(error_type: type[APIError]) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            error_type.status_code,
            json={
                "ok": False,
                "error": {"code": error_type.code, "message": "refused"},
            },
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        with pytest.raises(error_type, match="refused") as caught:
            c.identity_whoami({})
    assert caught.value.code == error_type.code
    assert caught.value.status_code == error_type.status_code
    assert attempts == 1


@pytest.mark.parametrize(
    "error_type", [httpx.ConnectError, httpx.ReadTimeout, httpx.WriteError]
)
def test_network_failures_are_controlled_and_never_retried(
    error_type: type[httpx.RequestError],
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise error_type(f"unsafe diagnostic {TOKEN}", request=request)

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        with pytest.raises(TransportError) as caught:
            c.create({"domain": "acme", "topic": "work", "data": {}})
    assert TOKEN not in str(caught.value)
    assert caught.value.status_code is None
    assert attempts == 1


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_failures_are_transport_errors_without_a_retry(status: int) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status, text=f"unsafe diagnostic {TOKEN}")

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        with pytest.raises(TransportError) as caught:
            c.identity_whoami({})
    assert caught.value.status_code == status
    assert TOKEN not in str(caught.value)
    assert attempts == 1


@pytest.mark.parametrize(
    ("status", "content"),
    [
        (200, b"not JSON"),
        (200, b"[]"),
        (200, b"null"),
        (200, b"{}"),
        (200, b'{"ok":1,"id":"t_test"}'),
        (200, b'{"ok":true}'),
        (200, b'{"ok":true,"id":[]}'),
        (200, b'{"ok":true,"id":NaN}'),
        (400, b'{"ok":true,"id":"t_test"}'),
        (400, b'{"ok":false}'),
        (400, b'{"ok":false,"error":{"code":"future","message":"bad"}}'),
        (400, b'{"ok":false,"error":{"code":"invalid","message":12}}'),
        (401, b'{"ok":false,"error":{"code":"invalid","message":"bad"}}'),
    ],
)
def test_malformed_responses_raise_protocol_errors(status: int, content: bytes) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(status, content=content))
    with Client("https://tasks.example", TOKEN, transport=transport) as client:
        with pytest.raises(ProtocolError):
            client.create({"domain": "acme", "topic": "work", "data": {}})


def test_redirects_do_not_send_the_credential_to_another_host() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            307, headers={"location": "https://other.example/v1/create"}
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        with pytest.raises(ProtocolError):
            c.create({"domain": "acme", "topic": "work", "data": {}})
    assert calls == 1


def test_server_error_messages_redact_the_credential() -> None:
    transport = httpx.MockTransport(
        lambda r: httpx.Response(
            401,
            json={"ok": False, "error": {"code": "unauthenticated", "message": TOKEN}},
        )
    )
    with Client("https://tasks.example", TOKEN, transport=transport) as client:
        with pytest.raises(APIError) as caught:
            client.identity_whoami({})
    assert str(caught.value) == "[redacted]"


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), -float("inf"), b"bytes", "\ud800"]
)
def test_unserializable_json_is_refused_before_sending(value: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid JSON must not be sent")

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        with pytest.raises(Invalid, match="valid JSON"):
            c.create(
                {
                    "domain": "acme",
                    "topic": "work",
                    "data": {"v": cast(p.JsonValue, value)},
                }
            )


def test_json_uses_compact_utf8_bytes_and_accurate_content_length() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert (
            request.content
            == '{"domain":"acme","topic":"work","data":{"text":"é😃"}}'.encode()
        )
        assert int(request.headers["content-length"]) == len(request.content)
        return httpx.Response(
            200, json={"ok": True, "id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAV"}
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as c:
        c.create({"domain": "acme", "topic": "work", "data": {"text": "é😃"}})


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"protocol": "v2", "service_version": "0.1.0"},
        {"protocol": "v1", "service_version": 1},
    ],
)
def test_malformed_version_is_controlled(body: dict[str, object]) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    with Client("https://tasks.example", TOKEN, transport=transport) as client:
        with pytest.raises(ProtocolError):
            client.version()


def test_close_releases_the_owned_transport() -> None:
    class Transport(httpx.BaseTransport):
        closed = False

        def handle_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

        def close(self) -> None:
            self.closed = True

    transport = Transport()
    client = Client("https://tasks.example", TOKEN, transport=transport)
    client.close()
    assert transport.closed


@pytest.mark.parametrize("token", ["", "has spaces", "nonascii-é", "line\nbreak"])
def test_invalid_credentials_are_refused_without_echoing_them(token: str) -> None:
    with pytest.raises(Invalid) as caught:
        Client("https://tasks.example", token)
    if token:
        assert token not in str(caught.value)


@pytest.mark.parametrize("label", ["", "has spaces", "a" * 257, "line\nbreak"])
def test_invalid_worker_labels_are_refused(label: str) -> None:
    with pytest.raises(Invalid):
        Client("https://tasks.example", TOKEN, label)


@pytest.mark.parametrize(
    "operation", ["create", "renew", "consume", "blob.put_url", "blob.get_url"]
)
def test_worker_per_call_timeout_caps_configured_phases(operation: str) -> None:
    seen: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json=example(operation, "response"))

    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(handler),
        timeout=httpx.Timeout(connect=2, read=None, write=0.5, pool=4),
    ) as client:
        if operation == "create":
            create = cast(p.CreateRequest, example(operation, "request"))
            client.create(create, timeout=1.25)
            client.create(create)
        elif operation == "renew":
            request = cast(p.RenewRequest, example(operation, "request"))
            client.renew(request, timeout=1.25)
            client.renew(request)
        elif operation == "consume":
            consume = cast(p.ConsumeRequest, example(operation, "request"))
            client.consume(consume, timeout=1.25)
            client.consume(consume)
        elif operation == "blob.put_url":
            put = cast(p.BlobPutUrlRequest, example(operation, "request"))
            client.blob_put_url(put, timeout=1.25)
            client.blob_put_url(put)
        else:
            get = cast(p.BlobGetUrlRequest, example(operation, "request"))
            client.blob_get_url(get, timeout=1.25)
            client.blob_get_url(get)
    assert seen == [
        {"connect": 1.25, "read": 1.25, "write": 0.5, "pool": 1.25},
        {"connect": 2, "read": None, "write": 0.5, "pool": 4},
    ]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_worker_timeout_cap_rejects_invalid_values_without_network(
    timeout: float,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid timeout must not send a request")

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Invalid):
            client.create(
                cast(p.CreateRequest, example("create", "request")), timeout=timeout
            )
        with pytest.raises(Invalid):
            client.renew(
                cast(p.RenewRequest, example("renew", "request")), timeout=timeout
            )
        with pytest.raises(Invalid):
            client.consume(
                cast(p.ConsumeRequest, example("consume", "request")), timeout=timeout
            )


def test_own_long_poll_extends_read_without_lengthening_other_phases() -> None:
    timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        return httpx.Response(
            404, json={"ok": False, "error": {"code": "empty", "message": "empty"}}
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Empty):
            client.own(
                {
                    "domain": "acme/pipeline",
                    "topic": "work/linux",
                    "hold_seconds": 60,
                    "wait_seconds": 30,
                },
                timeout=60,
            )
    assert timeouts[0]["read"] == 45
    # Connect, write and pool keep the client's configured cap.
    assert timeouts[0]["connect"] == 30


def test_own_read_floor_never_exceeds_the_caller_cap() -> None:
    timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        return httpx.Response(
            404, json={"ok": False, "error": {"code": "empty", "message": "empty"}}
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Empty):
            client.own(
                {
                    "domain": "acme/pipeline",
                    "topic": "work/linux",
                    "hold_seconds": 60,
                    "wait_seconds": 30,
                },
                timeout=2,
            )
    assert timeouts[0]["read"] == 2


def test_own_long_poll_extends_read_without_a_caller_cap() -> None:
    timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        return httpx.Response(
            404, json={"ok": False, "error": {"code": "empty", "message": "empty"}}
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Empty):
            client.own(
                {
                    "domain": "acme/pipeline",
                    "topic": "work/linux",
                    "hold_seconds": 60,
                    "wait_seconds": 30,
                }
            )
    # The default 30-second read limit would end exactly at the server's wait.
    assert timeouts[0] == {"connect": 30, "read": 45, "write": 30, "pool": 30}


def test_own_long_poll_keeps_unlimited_phases_unlimited() -> None:
    timeouts: list[dict[str, float | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float | None], request.extensions["timeout"]))
        return httpx.Response(
            404, json={"ok": False, "error": {"code": "empty", "message": "empty"}}
        )

    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(handler),
        timeout=None,
    ) as client:
        with pytest.raises(Empty):
            client.own(
                {
                    "domain": "acme/pipeline",
                    "topic": "work/linux",
                    "hold_seconds": 60,
                    "wait_seconds": 30,
                }
            )
    # Infinite phase limits would raise OverflowError in the socket layer.
    assert timeouts[0] == {"connect": None, "read": None, "write": None, "pool": None}


@pytest.mark.parametrize("refused", [True, False])
def test_own_empty_reports_a_refused_wait(refused: bool) -> None:
    error: dict[str, object] = {"code": "empty", "message": "empty"}
    if refused:
        error["wait_refused"] = True

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"ok": False, "error": error})

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Empty) as raised:
            client.own(
                {
                    "domain": "acme/pipeline",
                    "topic": "work/linux",
                    "hold_seconds": 60,
                    "wait_seconds": 30,
                }
            )
    assert raised.value.wait_refused is refused


def test_own_float_wait_also_extends_the_read_phase() -> None:
    timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        return httpx.Response(
            404, json={"ok": False, "error": {"code": "empty", "message": "empty"}}
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Empty):
            request = {
                "domain": "acme/pipeline",
                "topic": "work/linux",
                "hold_seconds": 60,
                "wait_seconds": 30.0,
            }
            client.own(cast(p.OwnRequest, request))
    # The service holds 30.0 like 30, so the answer must not be cut off.
    assert timeouts[0]["read"] == 45


@pytest.mark.parametrize(
    "wait", [3600, 10**400, float("inf")], ids=["hour", "huge", "inf"]
)
def test_own_out_of_range_wait_keeps_a_bounded_read_phase(wait: float) -> None:
    timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        return httpx.Response(
            400,
            json={
                "ok": False,
                "error": {"code": "invalid", "message": "Invalid request body"},
            },
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Invalid):
            client.own(cast(p.OwnRequest, {**WAIT_REQUEST, "wait_seconds": wait}))
    assert all(timeout["read"] <= 45 for timeout in timeouts)


def old_service(version: str) -> Callable[[httpx.Request], httpx.Response]:
    """A service that rejects Own's wait_seconds, as 0.3.0 does."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/version":
            return httpx.Response(
                200, json={"service_version": version, "protocol": "v1"}
            )
        if "wait_seconds" in json.loads(request.content):
            return httpx.Response(
                400,
                json={
                    "ok": False,
                    "error": {"code": "invalid", "message": "Invalid request body"},
                },
            )
        return httpx.Response(
            404, json={"ok": False, "error": {"code": "empty", "message": "empty"}}
        )

    return handler


WAIT_REQUEST: p.OwnRequest = {
    "domain": "acme/pipeline",
    "topic": "work/linux",
    "hold_seconds": 60,
    "wait_seconds": 30,
}


def test_own_names_an_old_service_and_the_opt_out() -> None:
    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(old_service("0.3.0")),
    ) as client:
        with pytest.raises(WaitUnsupported) as raised:
            client.own(WAIT_REQUEST)
        # The opt-out omits the field, which every service accepts.
        with pytest.raises(Empty):
            client.own(
                {"domain": "acme/pipeline", "topic": "work/linux", "hold_seconds": 60}
            )
    message = str(raised.value)
    assert "wait_seconds" in message
    assert "version 0.3.0" in message and "0.4.0 or later" in message
    assert "wait_seconds = 0" in message and "--wait-seconds 0" in message
    assert "must omit wait_seconds" in message
    assert isinstance(raised.value, Invalid)


@pytest.mark.parametrize("version", ["0.3.0", "0.5.0", "0.6.0", None])
@pytest.mark.parametrize("wait", [None, 0, 30])
def test_multi_topic_schema_refusal_gives_rollout_hint_with_or_without_wait(
    wait: int | None,
    version: str | None,
) -> None:
    paths: list[str] = []

    def reject(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/v1/version":
            if version is None:
                return httpx.Response(503)
            return httpx.Response(
                200, json={"service_version": version, "protocol": "v1"}
            )
        return httpx.Response(
            400,
            json={
                "ok": False,
                "error": {"code": "invalid", "message": "Invalid request body"},
            },
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(reject)
    ) as client:
        request: p.OwnRequest = {
            "domain": "acme/pipeline",
            "topics": ["work/linux", "work/any"],
            "hold_seconds": 60,
        }
        if wait is not None:
            request["wait_seconds"] = wait
        with pytest.raises(Invalid) as error:
            client.own(request)
    assert type(error.value) is Invalid
    assert "--wait-seconds" not in str(error.value)
    assert paths == ["/v1/own", "/v1/version"]
    if version in {"0.3.0", "0.5.0"}:
        assert f"version {version}" in str(error.value)
        assert "0.6.0 or later" in str(error.value)
    else:
        assert str(error.value) == "Invalid request body"


def test_own_explicit_zero_wait_also_names_an_old_service() -> None:
    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(old_service("0.3.0")),
    ) as client:
        with pytest.raises(WaitUnsupported, match="must omit wait_seconds"):
            client.own({**WAIT_REQUEST, "wait_seconds": 0})


@pytest.mark.parametrize("version", ["0.4.0", "1.2.3", "0.4.0rc1", "0.4.0+local"])
def test_own_invalid_from_a_current_service_stays_invalid(version: str) -> None:
    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(old_service(version)),
    ) as client:
        with pytest.raises(Invalid) as raised:
            client.own(WAIT_REQUEST)
    assert type(raised.value) is Invalid


def test_own_invalid_keeps_its_error_when_the_version_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/version":
            return httpx.Response(503)
        return old_service("0.3.0")(request)

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Invalid) as raised:
            client.own(WAIT_REQUEST)
    assert type(raised.value) is Invalid


def test_own_client_side_invalid_does_not_ask_for_the_version() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return old_service("0.3.0")(request)

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Invalid) as raised:
            client.own(cast(p.OwnRequest, {**WAIT_REQUEST, "bad": float("nan")}))
    assert type(raised.value) is Invalid
    assert paths == []


def test_own_version_lookup_keeps_within_the_caller_cap() -> None:
    timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        return old_service("0.3.0")(request)

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(WaitUnsupported):
            client.own(WAIT_REQUEST, timeout=3)
    assert timeouts[1] == {"connect": 3, "read": 3, "write": 3, "pool": 3}


@pytest.mark.parametrize("reported", ["0.4.1", "0.5.0", "unknown", None])
def test_create_idempotency_version_diagnostic_is_bounded_and_preserves_other_refusals(
    reported: str | None,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/version":
            if reported is None:
                return httpx.Response(503)
            return httpx.Response(
                200, json={"service_version": reported, "protocol": "v1"}
            )
        return httpx.Response(
            400,
            json={
                "ok": False,
                "error": {"code": "invalid", "message": "Invalid request body"},
            },
        )

    request: p.CreateRequest = {
        "domain": "acme/pipeline",
        "topic": "work",
        "data": {},
        "idempotency_key": "017f22e2-79b0-7cc3-98c4-dc0c0c07398f",
    }
    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(ProtocolError if reported == "0.4.1" else Invalid) as error:
            client.create(request, timeout=3)
    assert [str(r.url.path) for r in seen] == ["/v1/create", "/v1/version"]
    assert seen[1].extensions["timeout"] == {
        "connect": 3,
        "read": 3,
        "write": 3,
        "pool": 3,
    }
    if reported == "0.4.1":
        assert "version 0.4.1" in str(error.value) and "0.5.0 or later" in str(
            error.value
        )


def test_create_without_key_does_not_probe_version_on_invalid() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/create"
        return httpx.Response(
            400,
            json={
                "ok": False,
                "error": {"code": "invalid", "message": "Invalid request body"},
            },
        )

    with Client(
        "https://tasks.example", TOKEN, transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(Invalid):
            client.create({"domain": "acme/pipeline", "topic": "work", "data": {}})


def test_client_reloads_rotated_token_once_on_unauthenticated() -> None:
    seen: list[str] = []
    current_disk_token = "tl_new-token"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        if request.headers["authorization"] != "Bearer tl_new-token":
            return httpx.Response(
                401,
                json={
                    "ok": False,
                    "error": {"code": "unauthenticated", "message": "Invalid token"},
                },
            )
        return httpx.Response(
            200,
            json={
                "ok": True,
                "name": "mac-1",
                "domains": ["acme"],
                "scopes": {"create": [], "own": [], "read": []},
                "operator": False,
            },
        )

    loader_calls = 0

    def load_token() -> str:
        nonlocal loader_calls
        loader_calls += 1
        return current_disk_token

    with Client(
        "https://tasks.example",
        "tl_old-token",
        transport=httpx.MockTransport(handler),
        token_loader=load_token,
    ) as client:
        assert client.identity_whoami({})["name"] == "mac-1"
        assert client.identity_whoami({})["name"] == "mac-1"

    assert seen == [
        "Bearer tl_old-token",
        "Bearer tl_new-token",
        "Bearer tl_new-token",
    ]
    assert loader_calls == 1


def test_client_stops_retrying_401_when_token_unchanged_or_rejected() -> None:
    from tasklease.errors import ConfigError, Unauthenticated

    attempts = 0

    def reject(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        sent = request.headers["authorization"].removeprefix("Bearer ")
        return httpx.Response(
            401,
            json={
                "ok": False,
                "error": {"code": "unauthenticated", "message": f"bad {sent}"},
            },
        )

    # Same token on disk -> no retry.
    with Client(
        "https://tasks.example",
        "tl_same-token",
        transport=httpx.MockTransport(reject),
        token_loader=lambda: "tl_same-token",
    ) as client:
        with pytest.raises(Unauthenticated) as caught:
            client.identity_whoami({})
    assert attempts == 1
    assert "tl_same-token" not in str(caught.value)

    # Changed token that also fails -> at most one retry (2 total attempts) and redacts.
    attempts = 0
    tokens = iter(["tl_second-token", "tl_third-token"])
    with Client(
        "https://tasks.example",
        "tl_first-token",
        transport=httpx.MockTransport(reject),
        token_loader=lambda: next(tokens),
    ) as client:
        with pytest.raises(Unauthenticated) as caught:
            client.identity_whoami({})
    assert attempts == 2
    assert "tl_second-token" not in str(caught.value)

    # Reload failure (ConfigError, OSError, or invalid token) raises Unauthenticated.
    for loader in (
        lambda: (_ for _ in ()).throw(ConfigError("chmod 600")),
        lambda: (_ for _ in ()).throw(OSError("transient read failure")),
        lambda: "invalid token with spaces",
    ):
        attempts = 0
        with Client(
            "https://tasks.example",
            "tl_first-token",
            transport=httpx.MockTransport(reject),
            token_loader=loader,
        ) as client:
            with pytest.raises(Unauthenticated):
                client.identity_whoami({})
        assert attempts == 1


def test_client_401_retry_respects_call_timeout_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr("tasklease.client.time.monotonic", lambda: now)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        now += 6.0
        return httpx.Response(
            401,
            json={
                "ok": False,
                "error": {"code": "unauthenticated", "message": "expired"},
            },
        )

    with Client(
        "https://tasks.example",
        "tl_old",
        transport=httpx.MockTransport(handler),
        token_loader=lambda: "tl_new",
    ) as client:
        with pytest.raises(TransportError):
            client.create(
                {"domain": "acme/pipeline", "topic": "work", "data": {}}, timeout=5.0
            )


def test_client_own_401_retry_recomputes_wait_seconds_preserving_margin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr("tasklease.client.time.monotonic", lambda: now)
    sent_bodies: list[dict[str, object]] = []
    sent_timeouts: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        sent_bodies.append(cast(dict[str, object], json.loads(request.content)))
        sent_timeouts.append(cast(dict[str, float], request.extensions["timeout"]))
        if request.headers["authorization"] == "Bearer tl_old":
            now += 10.0
            return httpx.Response(
                401,
                json={
                    "ok": False,
                    "error": {"code": "unauthenticated", "message": "expired"},
                },
            )
        return httpx.Response(
            404,
            json={"ok": False, "error": {"code": "empty", "message": "empty"}},
        )

    original: p.OwnRequest = {
        "domain": "acme/pipeline",
        "topic": "work",
        "hold_seconds": 60,
        "wait_seconds": 20,
    }
    with Client(
        "https://tasks.example",
        "tl_old",
        transport=httpx.MockTransport(handler),
        token_loader=lambda: "tl_new",
    ) as client:
        with pytest.raises(Empty):
            client.own(original, timeout=25.0)
    # 25s timeout - 20s wait = 5s margin; 15s left -> retry waits 10s (5s margin).
    assert sent_bodies[0]["wait_seconds"] == 20
    assert sent_bodies[1]["wait_seconds"] == 10
    assert sent_timeouts[1]["read"] == 15.0
    assert original["wait_seconds"] == 20

    # If remaining budget is smaller than the margin, retry omits wait_seconds.
    sent_bodies.clear()
    now = 200.0

    def slow_handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        sent_bodies.append(cast(dict[str, object], json.loads(request.content)))
        if request.headers["authorization"] == "Bearer tl_old":
            now += 22.0
            return httpx.Response(
                401,
                json={
                    "ok": False,
                    "error": {"code": "unauthenticated", "message": "expired"},
                },
            )
        return httpx.Response(
            404,
            json={"ok": False, "error": {"code": "empty", "message": "empty"}},
        )

    with Client(
        "https://tasks.example",
        "tl_old",
        transport=httpx.MockTransport(slow_handler),
        token_loader=lambda: "tl_new",
    ) as client:
        with pytest.raises(Empty):
            client.own(original, timeout=25.0)
    assert "wait_seconds" not in sent_bodies[1]


def test_client_reload_lock_wait_respects_total_timeout() -> None:
    import threading
    import time as real_time

    entered_loader = threading.Event()
    release_loader = threading.Event()

    def stalled_loader() -> str:
        entered_loader.set()
        release_loader.wait(timeout=5)
        return "tl_new"

    def reject(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer tl_old":
            return httpx.Response(
                401,
                json={
                    "ok": False,
                    "error": {"code": "unauthenticated", "message": "expired"},
                },
            )
        return httpx.Response(
            200,
            json={
                "ok": True,
                "name": "mac-1",
                "domains": ["acme"],
                "scopes": {"create": [], "own": [], "read": []},
                "operator": False,
            },
        )

    with Client(
        "https://tasks.example",
        "tl_old",
        transport=httpx.MockTransport(reject),
        token_loader=stalled_loader,
    ) as client:
        first = threading.Thread(target=lambda: client.identity_whoami({}))
        first.start()
        assert entered_loader.wait(timeout=5)
        started = real_time.monotonic()
        with pytest.raises(TransportError, match="total_timeout"):
            client.blob_put_url(
                {
                    "domain": "acme",
                    "name": "log.txt",
                    "size": 10,
                    "sha256": "a" * 64,
                },
                total_timeout=0.05,
            )
        elapsed = real_time.monotonic() - started
        assert elapsed < 0.5
        release_loader.set()
        first.join(timeout=5)


def test_client_token_reload_is_thread_safe_under_concurrent_401() -> None:
    import threading

    barrier = threading.Barrier(2)
    loader_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer tl_old":
            barrier.wait(timeout=5)
            return httpx.Response(
                401,
                json={
                    "ok": False,
                    "error": {"code": "unauthenticated", "message": "expired"},
                },
            )
        return httpx.Response(
            200,
            json={
                "ok": True,
                "name": "mac-1",
                "domains": ["acme"],
                "scopes": {"create": [], "own": [], "read": []},
                "operator": False,
            },
        )

    def load_token() -> str:
        nonlocal loader_calls
        loader_calls += 1
        return "tl_fresh"

    results: list[str] = []
    with Client(
        "https://tasks.example",
        "tl_old",
        transport=httpx.MockTransport(handler),
        token_loader=load_token,
    ) as client:
        threads = [
            threading.Thread(
                target=lambda: results.append(client.identity_whoami({})["name"])
            )
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
    assert results == ["mac-1", "mac-1"]
    assert loader_calls == 1


def test_identity_update_explains_older_service() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/identity.update":
            return httpx.Response(
                400,
                json={
                    "ok": False,
                    "error": {"code": "invalid", "message": "Unknown operation"},
                },
            )
        if request.url.path == "/v1/version":
            return httpx.Response(
                200, json={"service_version": "0.7.1", "protocol": "v1"}
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(Invalid, match=r"0\.7\.1.*identity\.update.*0\.8\.0"):
            client.identity_update({"name": "linux-1", "operator": True})


def test_identity_update_preserves_error_on_current_service() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/identity.update":
            return httpx.Response(
                400,
                json={
                    "ok": False,
                    "error": {"code": "invalid", "message": "Unknown operation"},
                },
            )
        if request.url.path == "/v1/version":
            return httpx.Response(
                200, json={"service_version": "0.8.0", "protocol": "v1"}
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    with Client(
        "https://tasks.example",
        TOKEN,
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(Invalid, match="^Unknown operation$"):
            client.identity_update({"name": "linux-1", "operator": True})
