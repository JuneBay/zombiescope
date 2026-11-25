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
