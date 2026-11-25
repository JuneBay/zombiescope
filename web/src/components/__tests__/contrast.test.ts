// @vitest-environment node
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const css = readFileSync(resolve(__dirname, '../Tombstone.module.css'), 'utf8');

function luminance(hex: string): number {
  const h = hex.replace('#', '');
  const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255).map((v) =>
    v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4),
  );
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

/** Body of the first rule whose selector is exactly `selector`. */
function ruleBody(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const m = new RegExp(`(?:^|[}/])\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!m) throw new Error(`rule not found: ${selector}`);
  return m[1];
}

const HEX = /#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b/g;

function gradientColours(selector: string): string[] {
  const bg = /background:\s*linear-gradient\(([^;]*)\);/.exec(ruleBody(selector));
  if (!bg) throw new Error(`no gradient in ${selector}`);
  const colours = bg[1].match(HEX) ?? [];
  if (colours.length < 2) throw new Error(`expected 2+ gradient colours in ${selector}`);
  return colours;
}

function textColour(selector: string): string {
  const m = /(?:^|[;\s])color:\s*(#[0-9a-fA-F]{3,6})\s*;/.exec(ruleBody(selector));
  if (!m) throw new Error(`no colour in ${selector}`);
  return m[1];
}

const stoneRules = ['.stone', '.fresh .stone', '.weathered .stone', '.mossy .stone', '.ancient .stone'];
const epitaphTextRules = ['.stone', '.resourceType', '.displayId', '.region', '.cost'];

describe('contrast (REQ-GU-051): epitaph text on stone gradients', () => {
  for (const stone of stoneRules) {
    for (const text of epitaphTextRules) {
      it(`${text} on ${stone} is >= 4.5:1 at both gradient ends`, () => {
        const fg = textColour(text);
        for (const bg of gradientColours(stone)) {
          expect(contrast(fg, bg), `${text} ${fg} on ${stone} ${bg}`).toBeGreaterThanOrEqual(4.5);
        }
      });
    }
  }

  it('stones do not use filter or opacity (they would change the real contrast)', () => {
    for (const stone of stoneRules) {
      const body = ruleBody(stone);
      expect(body).not.toMatch(/\bfilter\s*:/);
      expect(body).not.toMatch(/\bopacity\s*:/);
    }
  });

  it('weathering gets darker from fresh to ancient', () => {
    const avg = (s: string) => {
      const l = gradientColours(s).map(luminance);
      return l.reduce((a, b) => a + b, 0) / l.length;
    };
    const order = ['.fresh .stone', '.weathered .stone', '.mossy .stone', '.ancient .stone'].map(avg);
    for (let i = 0; i < order.length - 1; i++) {
      expect(order[i]).toBeGreaterThan(order[i + 1]);
    }
  });

  it('contrast helper matches known WCAG values', () => {
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 1);
    expect(contrast('#777777', '#ffffff')).toBeCloseTo(4.48, 1);
  });
});