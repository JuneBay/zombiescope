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

  it('resurrect label (gold on its own dark background) is >= 4.5:1 over any backdrop', () => {
    const label = ruleBody('.resurrectLabel');
    const bg = /background:\s*rgba\((\d+),\s*(\d+),\s*(\d+),\s*([0-9.]+)\)/.exec(label);
    expect(bg, 'label needs a solid-ish rgba background').not.toBeNull();
    const [r, g, b, a] = [Number(bg![1]), Number(bg![2]), Number(bg![3]), Number(bg![4])];
    expect(a).toBeGreaterThanOrEqual(0.85);
    const fg = textColour('.resurrectLabel');
    // Worst cases behind the label: the gold moon and pure white.
    for (const back of [[255, 215, 0], [255, 255, 255]]) {
      const mix = [r, g, b].map((c, i) => Math.round(c * a + back[i] * (1 - a)));
      const hex = '#' + mix.map((v) => v.toString(16).padStart(2, '0')).join('');
      expect(contrast(fg, hex), `${fg} on ${hex}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('every stone tier has a fixed width and a min-height that grow with the tier', () => {
    const tiers = ['pebble', 'small', 'medium', 'large', 'colossal'];
    const w = tiers.map((t) => Number(/(?:^|[;\s])width:\s*(\d+)px/.exec(ruleBody(`.${t} .stone`))![1]));
    const h = tiers.map((t) => Number(/min-height:\s*(\d+)px/.exec(ruleBody(`.${t} .stone`))![1]));
    for (let i = 0; i < tiers.length - 1; i++) {
      expect(w[i]).toBeLessThan(w[i + 1]);
      expect(h[i]).toBeLessThan(h[i + 1]);
    }
  });
});
// ---------------------------------------------------------------------------
// Task 11.1 extension: every hex text colour outside the tombstones.
// ---------------------------------------------------------------------------
import { readdirSync } from 'node:fs';

const srcDir = resolve(__dirname, '../..');
const componentsDir = resolve(__dirname, '..');
const BG_MAIN = '#16213e';
// #16213e under the 10% gold hover overlay (banner and drop zone).
const BG_HOVER = '#2d3338';

/**
 * Text that never sits on BG_MAIN / BG_HOVER. Keyed by `file|selector|colour`.
 * Each entry names the background it really sits on; that pair is checked instead.
 */
const EXCEPTIONS: Record<string, string> = {
  // Hover state of the demo button: dark text on the solid gold button.
  'LandingScreen.module.css|.button:hover|#1a1a2e': '#ffd700',
  // Coroner panel text sits on the panel's own opaque background.
  'CoronerPanel.module.css|.panel|#e0e0e0': '#1a1a2e',
  // Hover state of the coroner buttons: dark text on the solid gold button.
  'CoronerPanel.module.css|.copyButton:hover, .resurrectButton:hover|#1a1a2e': '#ffd700',
};

interface TextColour {
  file: string;
  selector: string;
  colour: string;
}

function collectTextColours(): TextColour[] {
  const files = readdirSync(componentsDir)
    .filter((f) => f.endsWith('.module.css') && f !== 'Tombstone.module.css')
    .map((f) => ({ name: f, path: resolve(componentsDir, f) }));
  files.push({ name: 'index.css', path: resolve(srcDir, 'index.css') });
  const out: TextColour[] = [];
  for (const f of files) {
    const text = readFileSync(f.path, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    const ruleRe = /([^{}]+)\{([^{}]*)\}/g;
    let m: RegExpExecArray | null;
    while ((m = ruleRe.exec(text))) {
      const selector = m[1].trim().replace(/\s+/g, ' ');
      const declRe = /(?:^|[;\s])color:\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})\s*(?:;|$)/g;
      let d: RegExpExecArray | null;
      while ((d = declRe.exec(m[2]))) {
        out.push({ file: f.name, selector, colour: d[1].toLowerCase() });
      }
    }
  }
  return out;
}

describe('contrast (task 11.1): all text colours outside tombstones', () => {
  const colours = collectTextColours();

  it('finds the text colours it is supposed to check', () => {
    expect(colours.length).toBeGreaterThan(20);
    expect(colours.some((c) => c.file === 'MotionToggle.module.css')).toBe(true);
    expect(colours.some((c) => c.file === 'GraveyardScene.module.css')).toBe(true);
  });

  for (const c of colours) {
    const key = `${c.file}|${c.selector}|${c.colour}`;
    const exceptionBg = EXCEPTIONS[key];
    if (exceptionBg) {
      it(`${key} (exception) is >= 4.5:1 on ${exceptionBg}`, () => {
        expect(contrast(c.colour, exceptionBg)).toBeGreaterThanOrEqual(4.5);
      });
    } else {
      it(`${key} is >= 4.5:1 on ${BG_MAIN} and ${BG_HOVER}`, () => {
        expect(contrast(c.colour, BG_MAIN), `on ${BG_MAIN}`).toBeGreaterThanOrEqual(4.5);
        expect(contrast(c.colour, BG_HOVER), `on ${BG_HOVER}`).toBeGreaterThanOrEqual(4.5);
      });
    }
  }

  it('--color-text-* tokens are >= 4.5:1 on both backgrounds', () => {
    const tokens = readFileSync(resolve(srcDir, 'styles/tokens.css'), 'utf8');
    const found = [...tokens.matchAll(/--color-text-[a-z-]+:\s*(#[0-9a-fA-F]{6})/g)].map((m) => m[1]);
    expect(found.length).toBeGreaterThan(0);
    for (const hex of found) {
      expect(contrast(hex, BG_MAIN), hex).toBeGreaterThanOrEqual(4.5);
      expect(contrast(hex, BG_HOVER), hex).toBeGreaterThanOrEqual(4.5);
    }
  });
});
