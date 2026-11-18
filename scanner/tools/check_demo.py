#!/usr/bin/env python3
import json
from pathlib import Path

report = json.loads((Path(__file__).parent.parent.parent / 'web' / 'public' / 'demo' / 'report.json').read_text())
report_text = (Path(__file__).parent.parent.parent / 'web' / 'public' / 'demo' / 'report.json').read_text()

total = sum(f['monthly_cost_usd'] for f in report['findings'])
costs = [f['monthly_cost_usd'] for f in report['findings']]
ages = [f['age_days'] for f in report['findings']]
detector_ids = set(f['detector_id'] for f in report['findings'])

print('Demo report summary:')
print(f'  File size: {len(report_text)} bytes')
print(f'  Findings: {len(report["findings"])}')
print(f'  Regions: {len(report["meta"]["regions_scanned"])} - {sorted(report["meta"]["regions_scanned"])}')
print(f'  Detector types: {len(detector_ids)}')
print(f'  Detector IDs: {sorted(detector_ids)}')
print(f'  Total monthly cost: ${total:.2f}')
print(f'  Cost range: ${min(costs):.2f} - ${max(costs):.2f}')
print(f'  Age range: {min(ages)} - {max(ages)} days')
