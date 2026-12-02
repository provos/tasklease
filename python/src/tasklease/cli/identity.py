"""Identity administration and inspection."""

from __future__ import annotations

import argparse

from tasklease.cli.common import (
    client,
    connection_options,
    flag,
    message,
    optional_text,
    output,
    text,
)
from tasklease.errors import ConfigError
from tasklease.generated.protocol import IdentityUpdateRequest


def _split_globs(value: str, name: str, *, allow_empty: bool = False) -> list[str]:
    if allow_empty and value == "":
        return []
    result = value.split(",")
    if any(not item for item in result):
        raise ConfigError(f"--{name} contains an empty glob")
    return result


def _globs(args: argparse.Namespace, name: str) -> list[str]:
    value = optional_text(args, name)
    return [] if value is None else _split_globs(value, name)


def _update_domains(raw: object) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ConfigError("Domain names must be text")
    items: list[str] = raw
    if items == [""]:
        return []
    domains: list[str] = []
    for item in items:
        parts = item.split(",")
        if any(not part for part in parts):
            raise ConfigError("--domain contains an empty domain")
        domains.extend(parts)
    return domains


def _add(args: argparse.Namespace) -> int:
    domains: object = getattr(args, "domain", None)
    if not isinstance(domains, list):
        raise ConfigError("Give at least one --domain")
    checked_domains: list[str] = []
    for item in domains:
        if not isinstance(item, str):
            raise ConfigError("Domain names must be text")
        checked_domains.append(item)
    own, create = _globs(args, "own"), _globs(args, "create")
    with client(args, admin=True) as api:
        result = api.identity_add(
            {
                "name": text(args, "name"),
                "domains": checked_domains,
                "scopes": {"own": own, "create": create, "read": _globs(args, "read")},
                "operator": flag(args, "operator"),
            }
        )
    output(result)
    added = list(
        dict.fromkeys(f"{glob}/error" for glob in own if f"{glob}/error" not in create)
    )
    if added:
        message(f"Added create grants: {', '.join(added)}")
    message("Store the identity token securely; it is shown only once.")
    return 0


def _update(args: argparse.Namespace) -> int:
    request: IdentityUpdateRequest = {"name": text(args, "name")}
    domains = _update_domains(getattr(args, "domain", None))
    if domains is not None:
        request["domains"] = domains
    create = optional_text(args, "create")
    own = optional_text(args, "own")
    read = optional_text(args, "read")
    if create is not None or own is not None or read is not None:
        if create is None or own is None or read is None:
            raise ConfigError(
                "Updating scopes requires --create, --own, and --read together "
                '(pass "" to clear a scope list)'
            )
        request["scopes"] = {
            "create": _split_globs(create, "create", allow_empty=True),
            "own": _split_globs(own, "own", allow_empty=True),
            "read": _split_globs(read, "read", allow_empty=True),
        }
    operator_flag: object = getattr(args, "operator", None)
    if isinstance(operator_flag, bool):
        request["operator"] = operator_flag
    elif operator_flag is not None:
        raise ConfigError("--operator must be a boolean")
    if len(request) < 2:
        raise ConfigError(
            "Specify at least one of --domain, --create/--own/--read, "
            "or --operator/--no-operator"
        )
    with client(args, admin=True) as api:
        output(api.identity_update(request))
    return 0


def _revoke(args: argparse.Namespace) -> int:
    with client(args, admin=True) as api:
        output(api.identity_revoke({"name": text(args, "name")}))
    return 0


def _rotate(args: argparse.Namespace) -> int:
    with client(args, admin=True) as api:
        output(api.identity_rotate({"name": text(args, "name")}))
    message(
        "Store the replacement token securely; the old token expires within 60 seconds."
    )
    return 0


def _list(args: argparse.Namespace) -> int:
    with client(args, admin=True) as api:
        output(api.identity_list({}))
    return 0


def _whoami(args: argparse.Namespace) -> int:
    with client(args) as api:
        output(api.identity_whoami({}))
    return 0


def configure_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser("identity", help="Manage machine identities")
    commands = parser.add_subparsers(dest="identity_command", required=True)
    add = commands.add_parser("add", help="Issue an identity token")
    connection_options(add)
    add.add_argument("name")
    add.add_argument("--domain", action="append", required=True)
    for scope in ("own", "create", "read"):
        add.add_argument(f"--{scope}", help="Comma-separated topic globs")
    add.add_argument("--operator", action="store_true")
    add.set_defaults(handler=_add)
    update = commands.add_parser(
        "update", help="Update an identity's domains, scopes, or operator flag"
    )
    connection_options(update)
    update.add_argument("name")
    update.add_argument(
        "--domain",
        action="append",
        help='Comma-separated or repeated domain names ("" clears all domains)',
    )
    for scope in ("own", "create", "read"):
        update.add_argument(
            f"--{scope}",
            help=(
                'Comma-separated topic globs ("" clears; '
                "pass all three to replace scopes)"
            ),
        )
    update.add_argument(
        "--operator",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Promote or demote operator privilege (omit to leave unchanged)",
    )
    update.set_defaults(handler=_update)
    for name, handler in (("revoke", _revoke), ("rotate", _rotate), ("list", _list)):
        command = commands.add_parser(name)
        connection_options(command)
        if name != "list":
            command.add_argument("name")
        command.set_defaults(handler=handler)
    whoami = subparsers.add_parser("whoami", help="Show the current identity")
    connection_options(whoami)
    whoami.set_defaults(handler=_whoami)
