"""
T19 - Static analysis to enforce read-only API usage.

Parses every Python file under scanner/zombiescope/ and flags any method call,
on any object, whose name starts with a mutating AWS verb (boto3 snake_case
method names such as ``delete_volume`` or ``create_snapshot``).
"""

from __future__ import annotations

import ast
from pathlib import Path

SCANNER_DIR = Path(__file__).parent.parent / "zombiescope"

# Method-name prefixes that indicate a mutating AWS operation.
_MUTATING_PREFIXES = (
    "create_", "delete_", "terminate_", "stop_", "start_", "reboot_",
    "release_", "allocate_", "associate_", "disassociate_", "attach_",
    "detach_", "modify_", "put_", "update_", "remove_", "deregister_",
    "register_", "revoke_", "authorize_", "run_", "copy_", "import_",
    "enable_", "disable_", "tag_", "untag_", "add_tags", "remove_tags",
    "set_",
)


def _get_scanner_files() -> list[Path]:
    """Return all .py files under scanner/zombiescope/."""
    return sorted(SCANNER_DIR.rglob("*.py"))


def find_mutating_calls(source: str, filename: str = "<string>") -> list[tuple[str, int]]:
    """Return (method_name, line_no) for each mutating method call in source."""
    tree = ast.parse(source, filename=filename)
    found: list[tuple[str, int]] = []

    class Visitor(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
                if name.startswith(_MUTATING_PREFIXES):
                    found.append((name, node.lineno))
            self.generic_visit(node)

        def visit_Constant(self, node: ast.Constant) -> None:
            # String constants (e.g. exorcism-plan templates) are data, not calls.
            self.generic_visit(node)

    Visitor().visit(tree)
    return found


def test_read_only_enforcement() -> None:
    """No mutating method call anywhere in scanner/zombiescope."""
    files = _get_scanner_files()
    assert files, "no scanner files found"
    violations: list[str] = []
    for filepath in files:
        source = filepath.read_text(encoding="utf-8")
        for name, line_no in find_mutating_calls(source, str(filepath)):
            violations.append(f"{filepath.name}:{line_no}: {name}")
    assert not violations, "Mutating calls found:\n" + "\n".join(violations)


def test_checker_flags_mutating_calls() -> None:
    src = (
        'ec2.delete_volume(VolumeId="x")\n'
        'elbv2.delete_load_balancer(LoadBalancerArn="x")\n'
    )
    flagged = {name for name, _ in find_mutating_calls(src)}
    assert flagged == {"delete_volume", "delete_load_balancer"}


def test_checker_ignores_read_only_calls() -> None:
    src = (
        "ec2.describe_volumes()\n"
        "cw.get_metric_data(Queries=[])\n"
        "elb.describe_tags(LoadBalancerNames=[])\n"
        "paginator = ec2.get_paginator('describe_volumes')\n"
        "paginator.paginate()\n"
        "ec2.list_things()\n"
    )
    assert find_mutating_calls(src) == []


# ---------------------------------------------------------------------------
# Allowlist check: every use of an AWS client must be read-only.
#
# A name is treated as an AWS client when it is assigned from a ``.client(...)``
# call (``session.client("ec2")``, ``boto3.client("ec2")``). Every attribute
# used on a client (called directly or passed as a callable, for example
# ``aws_call(ec2.describe_addresses)``) must start with describe_, list_ or
# get_ (get_paginator / get_waiter are the paginator and waiter factories), or
# be one of the non-API helpers below. Paginators may only ``paginate``;
# waiters may only ``wait``.
# ---------------------------------------------------------------------------

_ALLOWED_CLIENT_PREFIXES = ("describe_", "list_", "get_")
_ALLOWED_CLIENT_ATTRS = frozenset({"meta", "exceptions", "can_paginate"})
_ALLOWED_PAGINATOR_ATTRS = frozenset({"paginate"})
_ALLOWED_WAITER_ATTRS = frozenset({"wait"})


def _assigned_from(tree: ast.AST, factory_attr: str) -> set[str]:
    """Names assigned from a call whose function is ``<anything>.<factory_attr>``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Call):
            func = node.value.func
            if isinstance(func, ast.Attribute) and func.attr == factory_attr:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        names.add(t.id)
    return names


def find_disallowed_client_uses(
    source: str, filename: str = "<string>"
) -> tuple[list[tuple[str, int]], set[str]]:
    """Return ([(``name.attr``, line)] for disallowed uses, set of client names found)."""
    tree = ast.parse(source, filename=filename)
    clients = _assigned_from(tree, "client")
    paginators = _assigned_from(tree, "get_paginator")
    waiters = _assigned_from(tree, "get_waiter")
    bad: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
            continue
        owner, attr = node.value.id, node.attr
        if owner in clients:
            ok = attr.startswith(_ALLOWED_CLIENT_PREFIXES) or attr in _ALLOWED_CLIENT_ATTRS
        elif owner in paginators:
            ok = attr in _ALLOWED_PAGINATOR_ATTRS
        elif owner in waiters:
            ok = attr in _ALLOWED_WAITER_ATTRS
        else:
            continue
        if not ok:
            bad.append((f"{owner}.{attr}", node.lineno))
    return bad, clients


def test_client_calls_are_allowlisted() -> None:
    """Every AWS client method used in scanner/zombiescope is describe_/list_/get_."""
    files = _get_scanner_files()
    assert files, "no scanner files found"
    violations: list[str] = []
    files_with_clients = set()
    for filepath in files:
        bad, clients = find_disallowed_client_uses(filepath.read_text(encoding="utf-8"), str(filepath))
        if clients:
            files_with_clients.add(filepath.name)
        violations.extend(f"{filepath.name}:{line}: {name}" for name, line in bad)
    assert not violations, "Non-read-only client use found:\n" + "\n".join(violations)
    # Guard against a vacuous pass: the checker must actually see the clients.
    expected = {
        "cli.py", "ebs_unattached.py", "elastic_ip.py", "load_balancer.py",
        "nat_gateway.py", "orphan_snapshot.py", "stopped_instance.py",
    }
    assert expected <= files_with_clients, expected - files_with_clients


def test_allowlist_checker_flags_non_read_calls() -> None:
    src = (
        "ec2 = session.client('ec2')\n"
        "ec2.describe_volumes()\n"
        "ec2.delete_volume(VolumeId='x')\n"
        "aws_call(ec2.release_address, AllocationId='x')\n"
        "elb = boto3.client('elb')\n"
        "elb.configure_health_check()\n"
        "p = ec2.get_paginator('describe_volumes')\n"
        "p.paginate()\n"
        "p.build_full_result()\n"
    )
    bad, clients = find_disallowed_client_uses(src)
    assert clients == {"ec2", "elb"}
    assert {name for name, _ in bad} == {
        "ec2.delete_volume",
        "ec2.release_address",
        "elb.configure_health_check",
        "p.build_full_result",
    }


def test_allowlist_checker_accepts_read_only_uses() -> None:
    src = (
        "ec2 = session.client('ec2', region_name='us-east-1')\n"
        "cw = session.client('cloudwatch')\n"
        "ec2.describe_volumes()\n"
        "aws_call(ec2.describe_addresses)\n"
        "cw.get_metric_data(MetricDataQueries=[])\n"
        "ec2.list_things()\n"
        "pag = ec2.get_paginator('describe_volumes')\n"
        "pag.paginate()\n"
        "w = ec2.get_waiter('volume_available')\n"
        "w.wait()\n"
        "ec2.meta.region_name\n"
        "ec2.exceptions.ClientError\n"
    )
    bad, clients = find_disallowed_client_uses(src)
    assert clients == {"ec2", "cw"}
    assert bad == []
