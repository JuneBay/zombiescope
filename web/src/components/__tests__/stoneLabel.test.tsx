// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen, cleanup } from '@testing-library/react';
import { Tombstone, typeLineBreakParts } from '../Tombstone';
import { SparedSection } from '../SparedSection';
import styles from '../Tombstone.module.css';
import demoReport from '../../../public/demo/report.json';
import type { Finding } from '../../types/report';

const findings = demoReport.findings as unknown as Finding[];
const css = readFileSync(resolve(__dirname, '../Tombstone.module.css'), 'utf8');

afterEach(() => cleanup());

// A part may end only after "::" or between a lowercase letter or digit and a capital.
function boundaryIsWordEdge(left: string, right: string): boolean {
  return left.endsWith('::') || (/[a-z0-9]$/.test(left) && /^[A-Z]/.test(right));
}

describe('tombstone type label wraps between words', () => {
  it('splits the demo types at "::" and camel-case edges only', () => {
    expect(typeLineBreakParts('AWS::EC2::Snapshot')).toEqual(['AWS::', 'EC2::', 'Snapshot']);
    expect(typeLineBreakParts('AWS::EC2::NatGateway')).toEqual(['AWS::', 'EC2::', 'Nat', 'Gateway']);
    expect(typeLineBreakParts('AWS::ElasticLoadBalancingV2::LoadBalancer')).toEqual([
      'AWS::', 'Elastic', 'Load', 'Balancing', 'V2::', 'Load', 'Balancer',
    ]);
    expect(typeLineBreakParts('AWS::EC2::EIP')).toEqual(['AWS::', 'EC2::', 'EIP']);
  });

  it('keeps every demo type intact and breaks only at word edges', () => {
    const types = new Set(findings.map((f) => f.resource_type));
    for (const t of types) {
      const parts = typeLineBreakParts(t);
      expect(parts.join('')).toBe(t);
      for (let i = 1; i < parts.length; i++) {
        expect(boundaryIsWordEdge(parts[i - 1], parts[i])).toBe(true);
      }
    }
  });

  it('renders the type text unchanged with <wbr> between the parts', () => {
    const f = findings.find((x) => x.resource_type === 'AWS::EC2::Snapshot');
    expect(f).toBeDefined();
    render(<Tombstone finding={f!} onOpen={() => {}} onResurrect={() => {}} />);
    const label = screen.getByText('AWS::EC2::Snapshot');
    expect(label.className).toBe(styles.resourceType);
    expect(label.querySelectorAll('wbr').length).toBe(2);
  });

  it('the 375 px rules do not make the stones shorter', () => {
    const at = css.indexOf('@media (max-width: 375px)');
    expect(at).toBeGreaterThanOrEqual(0);
    const mobile = css.slice(at);
    expect(mobile).toMatch(/\.pebble \.stone/);
    expect(mobile).not.toMatch(/(?:^|[;\s{])(?:min-)?height:\s*\d+px/);
  });

  it('the CSS no longer breaks the ID at any letter', () => {
    const block = /\.displayId\s*\{([^}]*)\}/.exec(css)?.[1] ?? '';
    expect(block).not.toMatch(/word-break:\s*break-all/);
    expect(block).toMatch(/overflow-wrap:\s*anywhere/);
  });
});

describe('spared tag command wraps only at its spaces', () => {
  it('renders one token span per word, text unchanged, and no break-all', () => {
    const f = findings.find((x) => x.detector_id === 'elastic_ip');
    expect(f).toBeDefined();
    const { container } = render(
      <SparedSection findings={[f!]} resurrected={new Set([f!.display_id])} onUnresurrect={() => {}} />,
    );
    const code = container.querySelector('code');
    expect(code).not.toBeNull();
    const text = code!.textContent ?? '';
    const tokens = [...code!.querySelectorAll('span')].map((s) => s.textContent);
    expect(tokens).toEqual(text.split(' '));
    expect(text).toContain(`--resources ${f!.display_id} `);
    const sparedCss = readFileSync(resolve(__dirname, '../SparedSection.module.css'), 'utf8');
    const block = /\.tagCode\s*\{([^}]*)\}/.exec(sparedCss)?.[1] ?? '';
    expect(block).not.toMatch(/word-break:\s*break-all/);
    expect(/\.tagToken\s*\{([^}]*)\}/.exec(sparedCss)?.[1] ?? '').toMatch(/display:\s*inline-block/);
  });
});

describe('spared card title and page end', () => {
  it('keeps the type and the ID as whole parts and leaves room after the section', () => {
    const f = findings.find((x) => x.detector_id === 'elastic_ip');
    expect(f).toBeDefined();
    const { container } = render(
      <SparedSection findings={[f!]} resurrected={new Set([f!.display_id])} onUnresurrect={() => {}} />,
    );
    const title = container.querySelector('h3');
    expect(title?.textContent).toBe(`${f!.resource_type} - ${f!.display_id}`);
    expect([...title!.querySelectorAll('span')].map((s) => s.textContent)).toEqual([f!.resource_type, f!.display_id]);
    const sparedCss = readFileSync(resolve(__dirname, '../SparedSection.module.css'), 'utf8');
    expect(/\.itemTitle\s*\{([^}]*)\}/.exec(sparedCss)?.[1] ?? '').not.toMatch(/word-break:\s*break-word/);
    expect(/\.titlePart\s*\{([^}]*)\}/.exec(sparedCss)?.[1] ?? '').toMatch(/display:\s*inline-block/);
    const end = container.querySelector('section + div');
    expect(end?.getAttribute('aria-hidden')).toBe('true');
    expect(/\.pageEnd\s*\{([^}]*)\}/.exec(sparedCss)?.[1] ?? '').toMatch(/height:\s*16rem/);
  });
});
