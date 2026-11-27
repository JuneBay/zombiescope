// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { CoronerPanel } from '../CoronerPanel';
import { SparedSection } from '../SparedSection';
import { parseReport } from '../../lib/parser';
import { sortFindings } from '../../lib/filters';
import { hasKnownAge } from '../../lib/findingText';
import demoReport from '../../../public/demo/report.json';
import type { Finding } from '../../types/report';

const findings = demoReport.findings as unknown as Finding[];
const byType = (id: string) => findings.filter((f) => f.detector_id === id);

afterEach(() => cleanup());

describe('tag command has --region (review 6, item 5)', () => {
  const instance = byType('stopped_instance')[0];
  const expected = `aws ec2 create-tags --resources ${instance.display_id} --tags Key=zombiescope:ignore,Value=true --region ${instance.region}`;

  it('CoronerPanel shows it', () => {
    render(<CoronerPanel finding={instance} onClose={() => {}} onResurrect={() => {}} />);
    expect(screen.getByText(expected)).toBeTruthy();
  });

  it('SparedSection shows it', () => {
    render(
      <SparedSection
        findings={[instance]}
        resurrected={new Set([instance.display_id])}
        onUnresurrect={() => {}}
      />,
    );
    // The command is split into one span per token; its text is unchanged.
    const code = screen.getByText((_, el) => el?.tagName === 'CODE' && el.textContent === expected);
    expect(code).toBeTruthy();
  });
});

describe('age display (review 6, item 6)', () => {
  for (const id of ['elastic_ip', 'load_balancer', 'nat_gateway']) {
    it(`${id} shows "not reported", not "0 days"`, () => {
      const f = byType(id)[0];
      const { container } = render(
        <CoronerPanel finding={f} onClose={() => {}} onResurrect={() => {}} />,
      );
      const dt = Array.from(container.querySelectorAll('dt')).find((d) => d.textContent === 'Age:')!;
      expect(dt.nextElementSibling!.textContent).toBe('not reported');
      expect(container.textContent).not.toMatch(/\b0 days\b/);
    });
  }

  it('ebs volume shows its age in days', () => {
    const f = byType('ebs_unattached')[0];
    const { container } = render(
      <CoronerPanel finding={f} onClose={() => {}} onResurrect={() => {}} />,
    );
    const dt = Array.from(container.querySelectorAll('dt')).find((d) => d.textContent === 'Age:')!;
    expect(dt.nextElementSibling!.textContent).toBe(`${f.age_days} days`);
  });

  it('"Age (oldest first)" puts unknown-age findings after every known-age one', () => {
    // A known-age finding with age 0 must still come before unknown-age ones.
    const youngVolume: Finding = { ...byType('ebs_unattached')[0], display_id: 'vol-young', age_days: 0 };
    const all = [...byType('nat_gateway'), ...byType('elastic_ip'), youngVolume, ...findings];
    const sorted = sortFindings(all, 'age_desc');
    const firstUnknown = sorted.findIndex((f) => !hasKnownAge(f));
    expect(firstUnknown).toBeGreaterThan(0);
    expect(sorted.slice(firstUnknown).every((f) => !hasKnownAge(f))).toBe(true);
    expect(sorted.slice(0, firstUnknown).every(hasKnownAge)).toBe(true);
    const known = sorted.slice(0, firstUnknown).map((f) => f.age_days);
    expect(known).toEqual([...known].sort((a, b) => b - a));
  });
});

describe('schema versions (review 6, item 7)', () => {
  it('accepts a 1.1.0 report (the demo)', () => {
    expect(demoReport.schema_version).toBe('1.1.0');
    expect(parseReport(demoReport).ok).toBe(true);
  });

  it('still accepts a 1.0.0 report', () => {
    const old = { ...demoReport, schema_version: '1.0.0' };
    const result = parseReport(old);
    expect(result.ok).toBe(true);
    if (result.ok) expect(result.report.schema_version).toBe('1.0.0');
  });

  it('rejects an unknown version', () => {
    const result = parseReport({ ...demoReport, schema_version: '2.0.0' });
    expect(result.ok).toBe(false);
  });
});
