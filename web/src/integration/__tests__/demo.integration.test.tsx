// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { render, screen, waitFor, within, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../../App';
import demoReport from '../../../public/demo/report.json';

// Sum of the demo findings' monthly costs (generated from the scanner's price tables).
const DEMO_TOTAL =
  Math.round(demoReport.findings.reduce((sum, f) => sum + f.monthly_cost_usd, 0) * 100) / 100;

describe('Demo graveyard integration', () => {
  beforeEach(() => {
    cleanup();
    // Mock fetch to return the demo report
    global.fetch = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('demo/report.json')) {
        return Promise.resolve(
          new Response(JSON.stringify(demoReport), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        );
      }
      return Promise.reject(new Error(`Unexpected fetch: ${url}`));
    }) as typeof fetch;

    // Clear localStorage
    localStorage.clear();
  });

  afterEach(() => {
    cleanup();
  });

  function getTombstoneCount(): number {
    try {
      const allButtons = screen.getAllByRole('button');
      return allButtons.filter(btn => {
        const label = btn.getAttribute('aria-label');
        return label && label.startsWith('Tombstone for');
      }).length;
    } catch {
      return 0;
    }
  }

  function getBannerTotal(): number {
    // the banner shows the total alone, e.g. "$314.17"; tombstones add " / month (estimate)"
    const el = screen.getByText(/^\$[\d,]+\.\d{2}$/);
    return Number(el.textContent!.replace(/[$,]/g, ''));
  }

  it('should load demo report and render 19 tombstones', async () => {
    render(<App />);

    // Click "Load demo graveyard"
    const loadDemoButton = screen.getByRole('button', { name: /load demo graveyard/i });
    await userEvent.click(loadDemoButton);

    // Wait for tombstones to render
    await waitFor(() => {
      expect(getTombstoneCount()).toBe(19);
    }, { timeout: 5000 });
  });

  it('should filter findings and show fewer tombstones', async () => {
    render(<App />);

    // Click "Load demo graveyard"
    const loadDemoButton = screen.getByRole('button', { name: /load demo graveyard/i });
    await userEvent.click(loadDemoButton);

    // Wait for scene to render with 19 tombstones
    await waitFor(() => {
      expect(getTombstoneCount()).toBe(19);
    }, { timeout: 5000 });

    expect(getBannerTotal()).toBeCloseTo(DEMO_TOTAL, 2);

    // Find and click first region checkbox to uncheck it
    const regionCheckboxes = screen.getAllByRole('checkbox');
    expect(regionCheckboxes.length).toBeGreaterThan(0);
    await userEvent.click(regionCheckboxes[0]);

    // After filtering, there should be fewer tombstones
    await waitFor(() => {
      expect(getTombstoneCount()).toBeLessThan(19);
    }, { timeout: 5000 });
    expect(getBannerTotal()).toBeLessThan(DEMO_TOTAL);
  });

  it('should show coroner panel and display cause of death', async () => {
    render(<App />);

    // Click "Load demo graveyard"
    const loadDemoButton = screen.getByRole('button', { name: /load demo graveyard/i });
    await userEvent.click(loadDemoButton);

    // Wait for scene to render
    await waitFor(() => {
      expect(getTombstoneCount()).toBe(19);
    }, { timeout: 5000 });

    // Find and click first tombstone
    const allButtons = screen.getAllByRole('button');
    const firstTombstone = allButtons.find(btn => {
      const label = btn.getAttribute('aria-label');
      return label && label.startsWith('Tombstone for');
    });
    expect(firstTombstone).toBeDefined();
    if (firstTombstone) {
      await userEvent.click(firstTombstone);
    }

    // Wait for coroner panel to open
    await waitFor(() => {
      const dialog = screen.getByRole('dialog');
      expect(dialog).toBeTruthy();
    }, { timeout: 5000 });

    // Check that cause_of_death is displayed
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/This EBS volume was created \d+ days ago and is not attached/)).toBeTruthy();
  });

  it('should resurrect a finding and move it to spared section', async () => {
    render(<App />);

    // Click "Load demo graveyard"
    const loadDemoButton = screen.getByRole('button', { name: /load demo graveyard/i });
    await userEvent.click(loadDemoButton);

    // Wait for scene to render
    await waitFor(() => {
      expect(getTombstoneCount()).toBe(19);
    }, { timeout: 5000 });

    // Find and click first tombstone
    const allButtons = screen.getAllByRole('button');
    const firstTombstone = allButtons.find(btn => {
      const label = btn.getAttribute('aria-label');
      return label && label.startsWith('Tombstone for');
    });
    expect(firstTombstone).toBeDefined();
    if (firstTombstone) {
      await userEvent.click(firstTombstone);
    }

    // Wait for coroner panel
    await waitFor(() => {
      const dialog = screen.getByRole('dialog');
      expect(dialog).toBeTruthy();
    }, { timeout: 5000 });

    // Click "Mark as intentionally alive" button
    const dialog = screen.getByRole('dialog');
    const resurrectButton = within(dialog).getByRole('button', { name: /mark as intentionally alive/i });
    await userEvent.click(resurrectButton);

    // Panel should close and 18 tombstones remain
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(getTombstoneCount()).toBe(18);
    }, { timeout: 5000 });

    // Spared section should list the finding that was opened, and the scene should not
    const openedId = firstTombstone!.getAttribute('aria-label')!.split(' ').pop()!;
    const spared = screen.getByRole('heading', { name: /Spared/ }).closest('section')!;
    expect(within(spared).getAllByText(new RegExp(openedId)).length).toBeGreaterThan(0);
    const stillInScene = screen.getAllByRole('button').some(
      (b) => b.getAttribute('aria-label') === firstTombstone!.getAttribute('aria-label'),
    );
    expect(stillInScene).toBe(false);
  }, 15000);

  it('keyboard: Enter on a tombstone resurrect button spares it and does not open the panel', async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole('button', { name: /load demo graveyard/i }));
    await waitFor(() => {
      expect(getTombstoneCount()).toBe(19);
    }, { timeout: 5000 });

    // Tab from the first tombstone to its inner resurrect button
    const firstTombstone = screen
      .getAllByRole('button')
      .find((b) => (b.getAttribute('aria-label') ?? '').startsWith('Tombstone for'))!;
    const tombstoneLabel = firstTombstone.getAttribute('aria-label')!;
    const displayId = tombstoneLabel.split(' ').pop()!;
    firstTombstone.focus();
    await user.tab();
    const resurrectBtn = document.activeElement as HTMLElement;
    expect(resurrectBtn.getAttribute('aria-label') ?? '').toMatch(/^Resurrect/);
    // Changed on purpose (review 8, item 10): the resurrect button is no longer
    // nested inside the open button; it is its sibling in the same container.
    expect(firstTombstone.contains(resurrectBtn)).toBe(false);
    expect(firstTombstone.parentElement!.contains(resurrectBtn)).toBe(true);

    await user.keyboard('{Enter}');

    await waitFor(() => {
      expect(getTombstoneCount()).toBe(18);
    }, { timeout: 5000 });
    expect(screen.queryByRole('dialog')).toBeNull();
    const spared = screen.getByRole('heading', { name: /Spared/ }).closest('section')!;
    expect(within(spared).getAllByText(new RegExp(displayId)).length).toBeGreaterThan(0);
    const stillInScene = screen
      .getAllByRole('button')
      .some((b) => b.getAttribute('aria-label') === tombstoneLabel);
    expect(stillInScene).toBe(false);
  }, 15000);
});




