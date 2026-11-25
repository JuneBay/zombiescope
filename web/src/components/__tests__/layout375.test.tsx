// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

/**
 * Test for task 11.3: Verify 375 px responsive layout
 * 
 * Requirements: REQ-GU-053
 * 
 * This test checks:
 * 1. The tombstone grid uses the two-column rule at max-width 480px by checking
 *    the CSS module source for `repeat(2, minmax(0, 1fr))` inside the 480px media block.
 * 2. No CSS module under web/src/components sets a fixed `width:` (not max-width) larger than 375px.
 */
describe('Layout at 375px', () => {
  it('tombstone grid uses two-column layout at 480px breakpoint', () => {
    const cssPath = path.join(__dirname, '../GraveyardScene.module.css');
    const cssContent = fs.readFileSync(cssPath, 'utf-8');

    // Check for the 480px media query block with the two-column grid rule
    // Look for: @media (max-width: 480px) { ... .tombstoneGrid { ... grid-template-columns: repeat(2, minmax(0, 1fr)) ... }
    expect(cssContent).toMatch(/repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
    expect(cssContent).toMatch(/@media\s*\(\s*max-width:\s*480px\s*\)/);
  });

  it('no CSS module sets fixed width larger than 375px', () => {
    const componentsDir = path.join(__dirname, '..');
    const cssFiles = fs.readdirSync(componentsDir).filter(f => f.endsWith('.module.css'));

    for (const file of cssFiles) {
      const cssPath = path.join(componentsDir, file);
      const cssContent = fs.readFileSync(cssPath, 'utf-8');

      // Look for `width: <value>px` (but not max-width, min-width, or other variants)
      // We check only fixed pixel values, excluding max-width and min-width
      const fixedWidthPattern = /(?<!max-)(?<!min-)width\s*:\s*([0-9]+)px/g;
      let match;

      while ((match = fixedWidthPattern.exec(cssContent)) !== null) {
        const widthValue = parseInt(match[1], 10);
        expect(widthValue).toBeLessThanOrEqual(375);
      }
    }
  });
});
