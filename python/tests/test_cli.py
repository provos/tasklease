"""Operator commands through their actual typed HTTP client boundary."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, cast

import httpx
import pytest

from tasklease import __version__
from tasklease.cli import main
from tasklease.client import Client
from tasklease.config import Config, load_config
from tasklease.generated.protocol import TaskSummary
from tasklease.testing import FakeBoard

IDENTITY_TOKEN = "tl_identity-secret"
ADMIN_TOKEN = "tla_admin-secret"
NOW = 2_000_000_000_000
DAY = 86_400_000
CUTOFF = NOW - 3 * DAY
SCHEMA = Path(__file__).resolve().parents[2] / "schema"


def body(request: httpx.Request) -> dict[str, object]:
    value: object = json.loads(request.content)
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def operation(request: httpx.Request) -> str:
    return request.url.path.rsplit("/", 1)[-1]


def example(name: str) -> dict[str, object]:
    value: object = json.loads(
        (SCHEMA / "examples" / name / "valid" / "response.json").read_text()
    )
    assert isinstance(value, dict)
    response: object = value["body"]
    assert isinstance(response, dict)
    return cast(dict[str, object], response)


def unexpected_request(request: httpx.Request) -> NoReturn:
    pytest.fail(f"Unexpected {operation(request)} request")


@dataclass
class CLI:
    config: Path
    requests: list[httpx.Request]
    respond: Callable[[httpx.Request], httpx.Response] = unexpected_request

    def run(self, args: Sequence[str]) -> int:
        return main(["--config", str(self.config), *args])


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CLI:
    for name in (
        "TL_CONFIG",
        "TL_URL",
        "TL_DOMAIN",
        "TL_AGENT_ID",
        "TL_WORKER",
        "TL_TOKEN",
        "TL_ADMIN_TOKEN",
        "TL_PROFILE",
        "TL_R2_ACCESS_KEY_ID",
        "TL_R2_SECRET_ACCESS_KEY",
        "CLOUDFLARE_API_TOKEN",
        "CLOUDFLARE_ACCOUNT_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TL_TOKEN", IDENTITY_TOKEN)
    monkeypatch.setenv("TL_ADMIN_TOKEN", ADMIN_TOKEN)
    config = tmp_path / "config.toml"
    config.write_text(
        'url="https://file.example"\ndomain="default-only"\nagent_id=false\n'
        '[token]\nfile="credential"\n'
    )
    command = CLI(config, [])

    def record(request: httpx.Request) -> httpx.Response:
        command.requests.append(request)
        return command.respond(request)

    def factory(
        url: str,
        token: str,
        worker_label: str = "cli",
        *,
        token_loader: Callable[[], str] | None = None,
    ) -> Client:
        return Client(
            url,
            token,
            worker_label,
            transport=httpx.MockTransport(record),
            token_loader=token_loader,
        )

    monkeypatch.setattr("tasklease.cli.common.Client", factory)
    return command


@pytest.mark.parametrize(
    ("args", "wire", "expected_body"),
    [
        (["identity", "list"], "identity.list", {}),
        (["identity", "revoke", "linux-1"], "identity.revoke", {"name": "linux-1"}),
        (["identity", "rotate", "linux-1"], "identity.rotate", {"name": "linux-1"}),
        (
            ["identity", "update", "linux-1", "--operator"],
            "identity.update",
            {"name": "linux-1", "operator": True},
        ),
        (
            ["identity", "update", "linux-1", "--no-operator"],
            "identity.update",
            {"name": "linux-1", "operator": False},
        ),
        (
            ["identity", "update", "linux-1", "--domain", "acme/a,acme/b"],
            "identity.update",
            {"name": "linux-1", "domains": ["acme/a", "acme/b"]},
        ),
        (
            [
                "identity",
                "update",
                "linux-1",
                "--domain",
                "acme/a",
                "--domain",
                "acme/b",
            ],
            "identity.update",
            {"name": "linux-1", "domains": ["acme/a", "acme/b"]},
        ),
        (
            ["identity", "update", "linux-1", "--domain", ""],
            "identity.update",
            {"name": "linux-1", "domains": []},
        ),
        (
            [
                "identity",
                "update",
                "linux-1",
                "--create",
                "",
                "--own",
                "",
                "--read",
                "",
            ],
            "identity.update",
            {"name": "linux-1", "scopes": {"create": [], "own": [], "read": []}},
        ),
        (
            [
                "identity",
                "update",
                "linux-1",
                "--create",
                "reply/*",
                "--own",
                "work/linux",
                "--read",
                "",
            ],
            "identity.update",
            {
                "name": "linux-1",
                "scopes": {
                    "create": ["reply/*"],
                    "own": ["work/linux"],
                    "read": [],
                },
            },
        ),
    ],
)
def test_identity_administration_uses_only_admin_environment_token(
    cli: CLI,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    wire: str,
    expected_body: dict[str, object],
) -> None:
    response = example(wire)
    cli.respond = lambda request: httpx.Response(200, json=response)
    assert cli.run(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == response
    assert ADMIN_TOKEN not in captured.err
    assert IDENTITY_TOKEN not in captured.err
    assert len(cli.requests) == 1
    assert operation(cli.requests[0]) == wire
    assert body(cli.requests[0]) == expected_body
    assert cli.requests[0].headers["authorization"] == f"Bearer {ADMIN_TOKEN}"


def test_identity_add_reports_automatic_error_grants_on_stderr(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.respond = lambda request: httpx.Response(
        200, json={"ok": True, "name": "linux-1", "token": "tl_new-identity"}
    )
    assert (
        cli.run(
            [
                "identity",
                "add",
                "linux-1",
                "--domain",
                "acme/a",
                "--domain",
                "acme/b",
                "--own",
                "verify/linux,verify/linux,verify/windows",
                "--create",
                "result/*,verify/windows/error",
                "--read",
                "**",
                "--operator",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {
        "ok": True,
        "name": "linux-1",
        "token": "tl_new-identity",
    }
    assert "Added create grants: verify/linux/error" in captured.err
    assert "verify/windows/error" not in captured.err
    assert "shown only once" in captured.err
    assert "tl_new-identity" not in captured.err
    assert body(cli.requests[0]) == {
        "name": "linux-1",
        "domains": ["acme/a", "acme/b"],
        "scopes": {
            "own": ["verify/linux", "verify/linux", "verify/windows"],
            "create": ["result/*", "verify/windows/error"],
            "read": ["**"],
        },
        "operator": True,
    }
    assert cli.requests[0].headers["authorization"] == f"Bearer {ADMIN_TOKEN}"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["identity", "update", "linux-1"], "Specify at least one"),
        (
            ["identity", "update", "linux-1", "--create", "reply/*"],
            "requires --create, --own, and --read together",
        ),
        (
            ["identity", "update", "linux-1", "--own", "work/linux", "--read", "**"],
            "requires --create, --own, and --read together",
        ),
        (
            ["identity", "update", "linux-1", "--domain", "acme,"],
            "--domain contains an empty domain",
        ),
        (
            ["identity", "update", "linux-1", "--domain", "", "--domain", "acme/a"],
            "--domain contains an empty domain",
        ),
        (
            [
                "identity",
                "update",
                "linux-1",
                "--create",
                "reply/*,",
                "--own",
                "",
                "--read",
                "",
            ],
            "--create contains an empty glob",
        ),
    ],
)
def test_identity_update_rejects_noop_and_partial_scopes_locally(
    cli: CLI,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    expected: str,
) -> None:
    assert cli.run(args) == 1
    assert expected in capsys.readouterr().err
    assert cli.requests == []


def test_whoami_uses_identity_token_and_outputs_only_json(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    response = example("identity.whoami")
    cli.respond = lambda request: httpx.Response(200, json=response)
    assert cli.run(["whoami"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == response
    assert captured.err == ""
    assert cli.requests[0].headers["authorization"] == f"Bearer {IDENTITY_TOKEN}"


@pytest.mark.parametrize(
    ("environment", "selected", "expected"),
    [
        (None, None, "default-only"),
        ("acme/environment", None, "acme/environment"),
        ("acme/environment", "acme/override", "acme/override"),
    ],
)
@pytest.mark.parametrize("remove", [False, True])
def test_declare_uses_configured_domain_or_explicit_override_and_identity_token(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    environment: str | None,
    selected: str | None,
    expected: str,
    remove: bool,
) -> None:
    if environment:
        monkeypatch.setenv("TL_DOMAIN", environment)
    cli.respond = lambda request: httpx.Response(200, json={"ok": True})
    args = ["topic", "declare", "verify/linux"]
    if selected:
        args.extend(["--domain", selected])
    if remove:
        args.append("--remove")
    assert cli.run(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"ok": True}
    assert captured.err == ""
    assert len(cli.requests) == 1
    assert operation(cli.requests[0]) == "topic.declare"
    assert body(cli.requests[0]) == {
        "domain": expected,
        "topic": "verify/linux",
        "declared": not remove,
    }
    assert cli.requests[0].headers["authorization"] == f"Bearer {IDENTITY_TOKEN}"


def test_declare_missing_domain_fails_before_network(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.config.write_text('url="https://file.example"\n')
    assert cli.run(["topic", "declare", "verify/linux"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "domain" in captured.err
    assert not cli.requests


@pytest.mark.parametrize("source", ["flag", "environment", "config"])
@pytest.mark.parametrize("value", ["", ".", "..", "Acme", "bad domain", "a" * 257])
def test_declare_invalid_domain_fails_before_network(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
    value: str,
) -> None:
    arguments = ["topic", "declare", "verify/linux"]
    if source == "flag":
        arguments.extend(["--domain", value])
    elif source == "environment":
        monkeypatch.setenv("TL_DOMAIN", value)
    else:
        cli.config.write_text(
            f'url="https://file.example"\ndomain={json.dumps(value)}\n'
        )
    assert cli.run(arguments) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "domain" in captured.err
    assert not cli.requests


def test_declare_explicit_domain_overrides_invalid_defaults(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.config.write_text('url="https://file.example"\ndomain=false\n')
    monkeypatch.setenv("TL_DOMAIN", "Invalid default is irrelevant")
    cli.respond = lambda request: httpx.Response(200, json={"ok": True})
    assert cli.run(["topic", "declare", "work/echo", "--domain", "acme/override"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert body(cli.requests[0])["domain"] == "acme/override"


def test_declare_uses_one_config_snapshot_for_domain_and_connection(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reads = 0

    def load_then_change_settings(
        path: Path | str | None = None, *, profile: str | None = None
    ) -> Config:
        nonlocal reads
        reads += 1
        selected = load_config(path, profile=profile)
        cli.config.write_text(
            'url="https://changed.example"\ndomain="changed"\nworker_label="changed"\n'
        )
        monkeypatch.setenv("TL_TOKEN", "tl_changed-token")
        return selected

    monkeypatch.setattr("tasklease.cli.common.load_config", load_then_change_settings)
    cli.respond = lambda request: httpx.Response(200, json={"ok": True})
    assert cli.run(["topic", "declare", "work/echo"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert reads == 1
    request = cli.requests[0]
    assert body(request)["domain"] == "default-only"
    assert request.url.host == "file.example"
    assert request.headers["authorization"] == f"Bearer {IDENTITY_TOKEN}"
    assert request.headers["x-worker"] == "cli"


@pytest.mark.parametrize(
    "folder", ["User config", "100%config", "%(prog)s", "%(missing)s"]
)
@pytest.mark.parametrize(
    "arguments",
    [
        ["--help"],
        ["topic", "declare", "--help"],
        ["service", "deploy", "--help"],
        ["service", "status", "--help"],
    ],
)
def test_cli_help_shows_platform_config_fallback(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    folder: str,
    arguments: list[str],
) -> None:
    directory = Path(tmp_path.anchor) / folder
    monkeypatch.setattr(
        "tasklease.config.user_config_path",
        lambda app, *, appauthor=None: directory,
    )
    with pytest.raises(SystemExit) as caught:
        main(arguments)
    assert caught.value.code == 0
    captured = capsys.readouterr()
    assert str(directory / "config.toml") in " ".join(captured.out.split())
    assert "TL_CONFIG" in captured.out
    assert captured.err == "" and not cli.requests


def test_identity_token_file_is_used_for_ordinary_commands_but_never_admin(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TL_TOKEN")
    monkeypatch.delenv("TL_ADMIN_TOKEN")
    cli.config.with_name("credential").write_text("tl_disk-token\n")
    cli.config.with_name("credential").chmod(0o600)
    cli.respond = lambda request: httpx.Response(200, json=example("identity.whoami"))
    assert cli.run(["whoami"]) == 0
    assert cli.requests[0].headers["authorization"] == "Bearer tl_disk-token"
    capsys.readouterr()
    assert cli.run(["identity", "list"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "TL_ADMIN_TOKEN" in captured.err
    assert len(cli.requests) == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX token permission bits")
@pytest.mark.parametrize("configured", [False, True])
def test_insecure_token_file_reports_fix_without_stdout_secret_or_request(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    configured: bool,
) -> None:
    monkeypatch.delenv("TL_TOKEN")
    if not configured:
        cli.config.write_text('url="https://file.example"\n')
    token = cli.config.with_name("credential" if configured else "token")
    token.write_text("tl_insecure-do-not-print")
    token.chmod(0o644)
    assert cli.run(["whoami"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "chmod 600" in captured.err
    assert "token.file" in captured.err
    assert "'token' beside the config by default" in captured.err
    assert "tl_insecure-do-not-print" not in captured.err
    assert "Traceback" not in captured.err
    assert not cli.requests


@pytest.mark.parametrize("leaf_override", [False, True])
def test_global_connection_options_and_leaf_overrides(
    cli: CLI,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    leaf_override: bool,
) -> None:
    global_config = tmp_path / "global.toml"
    leaf_config = tmp_path / "leaf.toml"
    global_config.write_text(
        'url="https://global-file.example"\nworker_label="global"\n'
    )
    leaf_config.write_text('url="https://leaf-file.example"\nworker_label="leaf"\n')
    cli.respond = lambda request: httpx.Response(200, json=example("identity.whoami"))
    args = ["--config", str(global_config), "--url", "https://global.example", "whoami"]
    if leaf_override:
        args.extend(["--config", str(leaf_config), "--url", "https://leaf.example"])
    assert main(args) == 0
    capsys.readouterr()
    request = cli.requests[0]
    assert request.url.host == ("leaf.example" if leaf_override else "global.example")
    assert request.headers["x-worker"] == ("leaf" if leaf_override else "global")


def test_topics_without_domain_visits_all_identity_domains_and_ignores_default(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TL_DOMAIN", "Invalid default is irrelevant")
    domains = ["acme/a", "acme/b"]

    def respond(request: httpx.Request) -> httpx.Response:
        if operation(request) == "identity.whoami":
            return httpx.Response(
                200, json={**example("identity.whoami"), "domains": domains}
            )
        assert operation(request) == "topics.list"
        return httpx.Response(200, json={"ok": True, "topics": []})

    cli.respond = respond
    assert cli.run(["topics", "--glob", "verify/**"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == [
        {"domain": name, "ok": True, "topics": []} for name in domains
    ]
    assert [operation(request) for request in cli.requests] == [
        "identity.whoami",
        "topics.list",
        "topics.list",
    ]
    assert [body(request) for request in cli.requests[1:]] == [
        {"domain": name, "glob": "verify/**"} for name in domains
    ]


def test_topics_explicit_domain_avoids_whoami_and_narrows_query(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.respond = lambda request: httpx.Response(200, json={"ok": True, "topics": []})
    assert cli.run(["topics", "--domain", "acme/selected"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == [
        {"domain": "acme/selected", "ok": True, "topics": []}
    ]
    assert len(cli.requests) == 1
    assert operation(cli.requests[0]) == "topics.list"
    assert body(cli.requests[0]) == {"domain": "acme/selected"}


def test_move_reads_then_atomically_consumes_one_copy(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    response = example("read")
    task_value = response["task"]
    assert isinstance(task_value, dict)
    task = cast(dict[str, object], task_value)
    task.update(id="t_live", data={"nested": {"result": "é"}, "count": 2})

    def respond(request: httpx.Request) -> httpx.Response:
        if operation(request) == "read":
            return httpx.Response(200, json=response)
        assert operation(request) == "consume"
        return httpx.Response(200, json={"ok": True, "ids": ["t_followup"]})

    cli.respond = respond
    assert (
        cli.run(
            ["move", "acme", "verify/linux/error", "t_live", "--to", "verify/linux"]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"ok": True, "ids": ["t_followup"]}
    assert [operation(request) for request in cli.requests] == ["read", "consume"]
    assert body(cli.requests[1]) == {
        "domain": "acme",
        "topic": "verify/linux/error",
        "id": "t_live",
        "tasks": [{"topic": "verify/linux", "data": task["data"]}],
    }


def test_move_consume_failure_leaves_no_create_or_delete(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if operation(request) == "read":
            return httpx.Response(200, json=example("read"))
        return httpx.Response(
            403,
            json={
                "ok": False,
                "error": {"code": "forbidden", "message": "not the holder"},
            },
        )

    cli.respond = respond
    assert cli.run(["move", "acme", "work/error", "t_live", "--to", "work"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not the holder" in captured.err
    assert [operation(request) for request in cli.requests] == ["read", "consume"]


def test_tasks_passes_cursor_and_returns_one_page_as_json(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    response = {"ok": True, "tasks": [], "cursor": "next-page"}
    cli.respond = lambda request: httpx.Response(200, json=response)
    assert cli.run(["tasks", "acme", "work", "--cursor", "previous-page"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == response
    assert len(cli.requests) == 1
    assert body(cli.requests[0]) == {
        "domain": "acme",
        "topic": "work",
        "cursor": "previous-page",
    }


def task_summary(identifier: str, *, lease: int, owned_count: int = 1) -> TaskSummary:
    return {
        "id": identifier,
        "origin_id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "created_at": 0,
        "lease_until": lease,
        "owned_count": owned_count,
        "creator": "creator",
        "owner": {"identity": "owner", "worker": "worker"} if owned_count else None,
        "owned_at": 1 if owned_count else None,
        "state": "available",
    }


@pytest.mark.parametrize("include_never_owned", [False, True])
def test_prune_walks_all_pages_and_topics_with_atomic_lease_guard(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    include_never_owned: bool,
) -> None:
    monkeypatch.setattr("tasklease.cli.tasks.time.time_ns", lambda: NOW * 1_000_000)
    pages = {
        ("work/a", None): {
            "ok": True,
            "tasks": [
                task_summary("t_delete", lease=CUTOFF - 1),
                task_summary("t_stale", lease=CUTOFF - 1),
            ],
            "cursor": "page-two",
        },
        ("work/a", "page-two"): {
            "ok": True,
            "tasks": [
                task_summary("t_forbidden", lease=CUTOFF - 1),
                task_summary("t_renewed", lease=CUTOFF - 1),
            ],
        },
        ("work/b", None): {
            "ok": True,
            "tasks": [
                task_summary("t_never", lease=CUTOFF - 1, owned_count=0),
                task_summary("t_current", lease=CUTOFF + 1),
                task_summary("t_boundary", lease=CUTOFF),
            ],
        },
    }

    def respond(request: httpx.Request) -> httpx.Response:
        payload = body(request)
        if operation(request) == "topics.list":
            assert payload == {"domain": "acme", "glob": "work/**"}
            return httpx.Response(
                200,
                json={"ok": True, "topics": [{"topic": "work/a"}, {"topic": "work/b"}]},
            )
        if operation(request) == "tasks.list":
            topic, cursor = payload["topic"], payload.get("cursor")
            assert isinstance(topic, str)
            assert cursor is None or isinstance(cursor, str)
            return httpx.Response(200, json=pages[topic, cursor])
        assert operation(request) == "delete"
        assert payload["lease_before"] == CUTOFF
        code = "not_found" if payload["id"] == "t_stale" else "forbidden"
        if payload["id"] in {"t_stale", "t_forbidden", "t_renewed"}:
            return httpx.Response(
                404 if code == "not_found" else 403,
                json={
                    "ok": False,
                    "error": {"code": code, "message": "changed while pruning"},
                },
            )
        return httpx.Response(200, json={"ok": True})

    cli.respond = respond
    args = ["prune", "acme", "--topic", "work/**", "--lease-older-than", "3d"]
    if include_never_owned:
        args.append("--all")
    assert cli.run(args) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "ok": True,
        "deleted": 2 if include_never_owned else 1,
        "skipped": 3,
    }
    deleted = [
        body(request)["id"]
        for request in cli.requests
        if operation(request) == "delete"
    ]
    assert deleted == [
        "t_delete",
        "t_stale",
        "t_forbidden",
        "t_renewed",
        *(["t_never"] if include_never_owned else []),
    ]
    listings = [
        body(request) for request in cli.requests if operation(request) == "tasks.list"
    ]
    assert listings == [
        {"domain": "acme", "topic": "work/a"},
        {"domain": "acme", "topic": "work/a", "cursor": "page-two"},
        {"domain": "acme", "topic": "work/b"},
    ]


@pytest.mark.parametrize("include_never_owned", [False, True])
def test_prune_dry_run_previews_matches_without_deleting_and_respects_created_at(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    include_never_owned: bool,
) -> None:
    monkeypatch.setattr("tasklease.cli.tasks.time.time_ns", lambda: NOW * 1_000_000)
    # Never-owned task whose lease_until = created_at - 5000 crosses cutoff,
    # while created_at itself is still at cutoff: must NOT match (and triggers
    # early pagination exit before page-2).
    borderline_never_owned = {
        **task_summary("t_recent_never", lease=CUTOFF - 5_000, owned_count=0),
        "created_at": CUTOFF,
    }
    old_never_owned = {
        **task_summary("t_old_never", lease=CUTOFF - 5_001, owned_count=0),
        "created_at": CUTOFF - 1,
    }
    server_held_skewed = {
        **task_summary("t_held_skewed", lease=CUTOFF - 10),
        "created_at": CUTOFF - 20,
        "state": "held",
    }

    def respond(request: httpx.Request) -> httpx.Response:
        payload = body(request)
        if operation(request) == "topics.list":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "topics": [
                        {"topic": "inbox/empty", "available": 0, "held": 0},
                        {"topic": "inbox/held-only", "available": 0, "held": 2},
                        {
                            "topic": "inbox/fresh",
                            "available": 3,
                            "held": 0,
                            "oldest_available_at": CUTOFF,
                        },
                        {"topic": "inbox/a", "available": 2, "held": 1},
                        {"topic": "inbox/b", "available": 1, "held": 0},
                    ],
                },
            )
        if operation(request) == "tasks.list":
            topic = payload["topic"]
            if topic in {"inbox/empty", "inbox/held-only", "inbox/fresh"}:
                raise AssertionError(
                    f"Topic {topic} should be skipped without tasks.list"
                )
            if topic == "inbox/a":
                if payload.get("cursor") == "page-two":
                    raise AssertionError(
                        "Should stop paginating once created_at >= cutoff"
                    )
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "tasks": [
                            server_held_skewed,
                            task_summary("t_owned", lease=CUTOFF - 1),
                            borderline_never_owned,
                        ],
                        "cursor": "page-two",
                    },
                )
            return httpx.Response(
                200,
                json={"ok": True, "tasks": [old_never_owned]},
            )
        raise AssertionError(f"Dry run must not call {operation(request)}")

    cli.respond = respond
    args = [
        "prune",
        "acme",
        "--topic",
        "inbox/**",
        "--lease-older-than",
        "3d",
        "--dry-run",
    ]
    if include_never_owned:
        args.append("--all")
    assert cli.run(args) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "ok": True,
        "dry_run": True,
        "would_delete": 2 if include_never_owned else 1,
        "topics": [
            {"topic": "inbox/a", "count": 1},
            *([{"topic": "inbox/b", "count": 1}] if include_never_owned else []),
        ],
    }
    assert all(operation(request) != "delete" for request in cli.requests)


def test_prune_fences_delete_against_concurrent_renewal_under_clock_skew(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server_now_ms = 1_700_000_000_000
    board = FakeBoard("acme", clock=lambda: server_now_ms)
    board.add_identity(
        "worker",
        IDENTITY_TOKEN,
        create=["work/**"],
        own=["work/**"],
        read=["work/**"],
    )
    with board.client(IDENTITY_TOKEN) as worker_client:
        worker_client.create({"domain": "acme", "topic": "work/a", "data": {}})
        owned = worker_client.own(
            {"domain": "acme", "topic": "work/a", "hold_seconds": 1}
        )["task"]
        # Advance server clock 2s so the lease is lapsed (state == "available")
        # and observed lease_until is 1s in the past.
        server_now_ms += 2_000

        # CLI clock is 5s ahead of server clock with --lease-older-than 1s,
        # so cutoff is 4s ahead of server_now_ms.
        cli_now_ms = server_now_ms + 5_000
        monkeypatch.setattr(
            "tasklease.cli.tasks.time.time_ns", lambda: cli_now_ms * 1_000_000
        )

        board_transport = board.transport()
        renewed = False

        def interleaved_respond(request: httpx.Request) -> httpx.Response:
            nonlocal renewed
            if operation(request) == "delete" and not renewed:
                renewed = True
                # Between List and Delete, the worker renews the task for 1s;
                # its new lease_until (server_now + 1s) is STILL below the
                # skewed CLI cutoff (server_now + 4s), so only fencing against
                # observed lease_until + 1 prevents deleting the live lease.
                worker_client.renew(
                    {
                        "domain": "acme",
                        "topic": "work/a",
                        "id": owned["id"],
                        "hold_seconds": 1,
                    }
                )
            forwarded = httpx.Request(
                request.method,
                f"{board.base_url}{request.url.path}",
                headers=request.headers,
                content=request.content,
            )
            return board_transport.handle_request(forwarded)

        cli.respond = interleaved_respond
        assert (
            cli.run(["prune", "acme", "--topic", "work/**", "--lease-older-than", "1s"])
            == 0
        )

    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"ok": True, "deleted": 0, "skipped": 1}
    delete_requests = [
        body(request) for request in cli.requests if operation(request) == "delete"
    ]
    assert len(delete_requests) == 1
    assert delete_requests[0]["lease_before"] == owned["lease_until"] + 1
    assert owned["id"] in board.tasks


@pytest.mark.parametrize("age", ["0s", "12", "1.5h", "-1d"])
def test_prune_rejects_invalid_age_without_network(
    cli: CLI, capsys: pytest.CaptureFixture[str], age: str
) -> None:
    assert (
        cli.run(["prune", "acme", "--topic", "work", f"--lease-older-than={age}"]) == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Age must be positive" in captured.err
    assert cli.requests == []


@pytest.mark.parametrize("status", [403, 500])
def test_service_errors_return_one_with_json_stdout_empty(
    cli: CLI, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    cli.respond = lambda request: httpx.Response(
        status,
        json={"ok": False, "error": {"code": "forbidden", "message": "scope refused"}},
    )
    assert cli.run(["whoami"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        "scope refused" in captured.err if status == 403 else "HTTP 500" in captured.err
    )
    assert "Traceback" not in captured.err
    assert IDENTITY_TOKEN not in captured.err
    assert len(cli.requests) == 1


def test_missing_service_url_has_actionable_message_without_network(
    cli: CLI, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.config.unlink()
    assert cli.run(["whoami"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "URL" in captured.err and "--url" in captured.err
    assert cli.requests == []


@pytest.mark.parametrize(
    "args", [["--help"], ["--version"], ["service", "deploy", "--help"]]
)
def test_help_and_version_need_no_config_credentials_or_node(
    cli: CLI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
) -> None:
    cli.config.write_text("malformed = [")
    monkeypatch.delenv("TL_TOKEN")
    monkeypatch.delenv("TL_ADMIN_TOKEN")
    monkeypatch.setenv("PATH", "")
    with pytest.raises(SystemExit) as caught:
        cli.run(args)
    assert caught.value.code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    if args == ["--version"]:
        assert captured.out.strip() == f"tl {__version__}"
    elif args[0] == "service":
        assert "Node.js" in captured.out
        assert "TL_R2_SECRET_ACCESS_KEY" in captured.out
        assert "TL_ADMIN_TOKEN" in captured.out
    else:
        assert "A leased task board" in captured.out
    assert cli.requests == []


def test_deploy_without_node_explains_how_to_proceed(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", "")
    assert cli.run(["service", "deploy", "--dry-run"]) == 4
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Install Node.js" in captured.err
    assert "npx" in captured.err
    assert cli.requests == []


def test_cli_profile_selects_token_and_reloads_rotated_token_on_401(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TL_TOKEN")
    adviser_token = cli.config.with_name("adviser.token")
    adviser_token.write_text("tl_adviser-old\n")
    adviser_token.chmod(0o600)
    cli.config.write_text(
        'url = "https://file.example"\n'
        'domain = "default-only"\n'
        "[profiles.adviser]\n"
        'worker_label = "adviser-cli"\n'
        '[profiles.adviser.token]\nfile = "adviser.token"\n'
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer tl_adviser-old":
            adviser_token.write_text("tl_adviser-new\n")
            return httpx.Response(
                401,
                json={
                    "ok": False,
                    "error": {"code": "unauthenticated", "message": "rotated"},
                },
            )
        return httpx.Response(200, json=example("identity.whoami"))

    cli.respond = respond
    assert cli.run(["--profile", "adviser", "whoami"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert [r.headers["authorization"] for r in cli.requests] == [
        "Bearer tl_adviser-old",
        "Bearer tl_adviser-new",
    ]
    assert cli.requests[0].headers["x-worker"] == "adviser-cli"


def test_queue_command_reports_states_counts_pollers_and_truncation(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    now_ms = 2_000_000_000_000
    monkeypatch.setattr("tasklease.cli.tasks.time.time_ns", lambda: now_ms * 1_000_000)
    tasks_page = [
        {
            "id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "origin_id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "created_at": now_ms - 12_500,
            "lease_until": now_ms - 17_500,
            "owned_count": 0,
            "creator": "mac-1",
            "owner": None,
            "owned_at": None,
            "state": "available",
        },
        {
            # Client clock is ahead of lease_until, but server says held: trust server.
            "id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAW",
            "origin_id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAW",
            "created_at": now_ms - 30_000,
            "lease_until": now_ms - 5_000,
            "owned_count": 1,
            "creator": "mac-1",
            "owner": {"identity": "linux-1", "worker": "verify-a"},
            "owned_at": now_ms - 10_000,
            "state": "held",
        },
        {
            "id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAX",
            "origin_id": "t_01ARZ3NDEKTSV4RRFFQ69G5FAX",
            "created_at": now_ms - 90_000,
            "lease_until": now_ms - 1_000,
            "owned_count": 1,
            "creator": "mac-1",
            "owner": {"identity": "linux-1", "worker": "verify-a"},
            "owned_at": now_ms - 80_000,
            "state": "available",
        },
    ]
    pollers = [
        {
            "identity": "linux-1",
            "worker": "verify-a",
            "last_polled_at": now_ms - 5_000,
            "last_owned_at": now_ms - 10_000,
        }
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        if operation(request) == "tasks.list":
            if body(request).get("cursor") == "page-2":
                return httpx.Response(200, json={"ok": True, "tasks": tasks_page[2:]})
            return httpx.Response(
                200,
                json={"ok": True, "tasks": tasks_page[:2], "cursor": "page-2"},
            )
        if operation(request) == "topic.pollers":
            return httpx.Response(200, json={"ok": True, "pollers": pollers})
        pytest.fail(f"Unexpected operation {operation(request)}")

    cli.respond = respond
    assert cli.run(["queue", "verify/linux"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["domain"] == "default-only"
    assert result["topic"] == "verify/linux"
    assert result["counts"] == {"available": 1, "held": 1, "lapsed": 1, "total": 3}
    assert result["truncated"] is False
    assert [t["state"] for t in result["tasks"]] == ["available", "held", "lapsed"]
    assert [t["age_seconds"] for t in result["tasks"]] == [12, 30, 90]
    assert result["pollers"] == pollers

    # Exact page boundary with more pages reports truncated=True without extra RPC.
    assert cli.run(["queue", "verify/linux", "--limit", "2"]) == 0
    limited = json.loads(capsys.readouterr().out)
    assert limited["counts"]["total"] == 2
    assert limited["truncated"] is True

    # Invalid topic or limit fails locally before network.
    before = len(cli.requests)
    assert cli.run(["queue", "Bad Topic"]) == 1
    assert "topic" in capsys.readouterr().err
    for bad_limit in ("0", "-1"):
        assert cli.run(["queue", "verify/linux", "--limit", bad_limit]) == 1
        assert "limit" in capsys.readouterr().err
    assert len(cli.requests) == before


def test_service_commands_ignore_tl_profile_and_reject_profile_flag(
    cli: CLI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TL_PROFILE", "adviser")
    monkeypatch.setattr(
        "tasklease.cli.service.status",
        lambda config, environ: {"profile": config.profile, "ok": True},
    )
    assert cli.run(["service", "status"]) == 0
    assert json.loads(capsys.readouterr().out) == {"profile": None, "ok": True}

    assert cli.run(["--profile", "adviser", "service", "status"]) == 4
    assert "--profile" in capsys.readouterr().err
