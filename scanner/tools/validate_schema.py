#!/usr/bin/env python3
"""Quick script to validate the demo report."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from zombiescope.report import _validate_against_schema

demo_report = json.loads((Path(__file__).parent.parent.parent / 'web' / 'public' / 'demo' / 'report.json').read_text())
try:
    _validate_against_schema(demo_report)
    print('✓ Demo report validates against schema')
    print(f'  Schema version: {demo_report["schema_version"]}')
    print(f'  Findings: {len(demo_report["findings"])}')
    print(f'  Regions: {len(demo_report["meta"]["regions_scanned"])}')
except Exception as e:
    print(f'✗ Validation failed: {e}')
    sys.exit(1)
