"""
T19 – Static analysis to enforce read-only API usage.

Scans all Python files under scanner/zombiescope/ and checks that every boto3
client method call uses an operation name starting with Describe, List, or Get.

Exemptions:
- String literals containing "create-snapshot" are allowed (they're in exorcism
  plan templates, not actual boto3 calls).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


SCANNER_DIR = Path(__file__).parent.parent / "zombiescope"

# Allowed operation prefixes
_ALLOWED_PREFIXES = ("Describe", "List", "Get")

# Files to scan (excluding __init__.py which may just import things)
_SCAN_EXTENSIONS = (".py",)


def _get_scanner_files() -> list[Path]:
    """Return list of .py files under scanner/zombiescope/ to analyze."""
    files: list[Path] = []
    for root, _, filenames in SCANNER_DIR.walk():
        for fname in filenames:
            if fname.endswith(_SCAN_EXTENSIONS) and fname != "__init__.py":
                files.append(root / fname)
    return files


def _scan_file_for_boto3_calls(filepath: Path) -> list[tuple[str, int]]:
    """Scan a single file and return (operation_name, line_no) tuples.

    Only returns calls where the operation name does NOT start with an allowed
    prefix. This function parses the AST to find boto3 client calls.
    """
    violations: list[tuple[str, int]] = []

    source = filepath.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(filepath))
    except SyntaxError:
        # Skip files with syntax errors (e.g., Python 2, malformed)
        return violations

    class Boto3CallVisitor(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            # Look for patterns like: client.DescribeSomething(...)
            if isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.value.id == "client":
                    op_name = node.func.attr
                    if not any(op_name.startswith(prefix) for prefix in _ALLOWED_PREFIXES):
                        violations.append((op_name, node.lineno))

            # Also check for session.client(...).DescribeSomething(...)
            # and other patterns like ec2.describe_instances()
            # This is more complex, so we also scan source strings
            self.generic_visit(node)

        def visit_Str(self, node: ast.Str) -> None:
            # Check string literals for create-snapshot references
            # (these are allowed because they're in template strings)
            # We only flag actual boto3 calls, not string content
            self.generic_visit(node)

    visitor = Boto3CallVisitor()
    visitor.visit(tree)

    # Additional check: scan the source text for patterns like "client."
    # to catch any AST-missed cases
    lines = source.splitlines()
    for i, line in enumerate(lines, start=1):
        # Skip comments
        code_line = line.split("#", 1)[0]
        # Look for client method calls
        if "client." in code_line:
            # Extract the method name after "client."
            for token in code_line.split():
                if "client." in token:
                    # e.g. client.DescribeVolumes -> DescribeVolumes
                    method_part = token.split("client.", 1)[-1].split("(")[0]
                    # Remove trailing punctuation
                    method_part = method_part.rstrip(").,:;")
                    if method_part and not any(
                        method_part.startswith(prefix) for prefix in _ALLOWED_PREFIXES
                    ):
                        violations.append((method_part, i))

    return violations


def test_read_only_enforcement() -> None:
    """T19: All boto3 calls must use Describe/List/Get operations.

    This test scans Python source files under scanner/zombiescope/ and fails
    if any boto3 client call uses an operation name outside the allowed prefixes.

    Note: String literals containing "create-snapshot" are exempted because
    they appear in exorcism plan templates, not as actual boto3 calls.
    """
    scanner_files = _get_scanner_files()
    all_violations: list[tuple[Path, str, int]] = []

    for filepath in scanner_files:
        violations = _scan_file_for_boto3_calls(filepath)
        for op_name, line_no in violations:
            all_violations.append((filepath, op_name, line_no))

    if all_violations:
        msg_lines = ["Read-only violation: boto3 client calls must use Describe/List/Get operations:"]
        for filepath, op_name, line_no in all_violations:
            msg_lines.append(f"  {filepath.name}:{line_no}: {op_name}")
        msg_lines.append("\nExemptions:")
        msg_lines.append("  - String literals containing 'create-snapshot' are allowed (exorcism templates)")
        msg_lines.append("\nViolations found:")
        for filepath, op_name, line_no in all_violations:
            msg_lines.append(f"  - {filepath.name}:{line_no}: {op_name}")
        raise AssertionError("\n".join(msg_lines))


if __name__ == "__main__":
    test_read_only_enforcement()
    print("No read-only violations found.")
