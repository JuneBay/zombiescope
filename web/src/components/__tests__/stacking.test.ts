// @vitest-environment node
// jsdom cannot see paint order, so this reads the component CSS directly.
// GraveyardScene's `.background` is position:fixed, z-index:0 with an opaque
// gradient. Any block rendered next to it in the graveyard view must be
// positioned and have z-index >= 1, or the background is painted over it.
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const componentsDir = resolve(__dirname, '..');

/** [css file, root selector of the block App.tsx renders in the graveyard view] */
const GRAVEYARD_VIEW_BLOCKS: Array<[string, string]> = [
  ['ReportNotices.module.css', '.notices'],
  ['GraveyardScene.module.css', '.content'],
  ['CoronerPanel.module.css', '.overlay'],
  ['SparedSection.module.css', '.sparedSection'],
];

function ruleBody(file: string, selector: string): string {
  const css = readFileSync(resolve(componentsDir, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const m = new RegExp(`(?:^|})\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!m) throw new Error(`rule not found: ${file} ${selector}`);
  return m[1];
}

describe('stacking: blocks next to the fixed .background must paint above it', () => {
  it('the background is the fixed, opaque layer this test guards against', () => {
    const body = ruleBody('GraveyardScene.module.css', '.background');
    expect(body).toMatch(/position:\s*fixed/);
    expect(body).toMatch(/z-index:\s*0\b/);
  });

  for (const [file, selector] of GRAVEYARD_VIEW_BLOCKS) {
    it(`${file} ${selector} is positioned with z-index >= 1`, () => {
      const body = ruleBody(file, selector);
      expect(body, 'needs position relative, absolute, sticky or fixed').toMatch(
        /(?:^|[;\s])position:\s*(relative|absolute|sticky|fixed)\s*;/,
      );
      const z = /(?:^|[;\s])z-index:\s*(-?\d+)\s*;/.exec(body);
      expect(z, 'needs a z-index').not.toBeNull();
      expect(Number(z![1])).toBeGreaterThanOrEqual(1);
    });
  }
});
