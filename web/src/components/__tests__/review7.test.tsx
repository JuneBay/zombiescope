// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { Tombstone } from '../Tombstone';
import { CoronerPanel } from '../CoronerPanel';
import styles from '../Tombstone.module.css';
import demoReport from '../../../public/demo/report.json';
import type { Finding } from '../../types/report';

const findings = demoReport.findings as unknown as Finding[];
const byType = (id: string) => findings.filter((f) => f.detector_id === id);

afterEach(() => cleanup());

function renderStone(finding: Finding): HTMLElement {
  render(<Tombstone finding={finding} onOpen={() => {}} onResurrect={() => {}} />);
  return screen.getByRole('button', { name: new RegExp(`^Tombstone for .*${finding.display_id}$`) });
}

describe('moss for unknown age (review 7, item 11)', () => {
  for (const id of ['elastic_ip', 'load_balancer', 'nat_gateway']) {
    it(`${id} stones draw no moss level`, () => {
      const list = byType(id);
      expect(list.length).toBeGreaterThan(0);
      for (const f of list) {
        const stone = renderStone(f);
        expect(stone.getAttribute('data-moss')).toBe('unknown');
        for (const level of ['fresh', 'weathered', 'mossy', 'ancient']) {
          expect(stone.className.split(/\s+/)).not.toContain(styles[level]);
        }
        cleanup();
      }
    });
  }

  it('an Elastic IP with age_days 0 gets no moss level (not "fresh")', () => {
    const eip = { ...byType('elastic_ip')[0], age_days: 0 };
    expect(renderStone(eip).getAttribute('data-moss')).toBe('unknown');
  });

  it('types with a real age keep their moss level', () => {
    const old = { ...byType('ebs_unattached')[0], age_days: 200 };
    expect(renderStone(old).getAttribute('data-moss')).toBe('ancient');
    cleanup();
    const young = { ...byType('ebs_unattached')[0], age_days: 3 };
    expect(renderStone(young).getAttribute('data-moss')).toBe('fresh');
  });
});

describe('coroner dialog is modal (review 7, item 11)', () => {
  it('has role="dialog" and aria-modal="true"', () => {
    render(<CoronerPanel finding={findings[0]} onClose={() => {}} onResurrect={() => {}} />);
    const dialog = screen.getByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
  });
});
