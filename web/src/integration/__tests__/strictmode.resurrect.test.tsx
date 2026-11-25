// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { render, screen, waitFor, within, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../../App';
import demoReport from '../../../public/demo/report.json';

const KEY = 'zombiescope:resurrected';
const SAVED = ['vol-demo0001', 'nat-demo0013'];

describe('Resurrect list under React.StrictMode', () => {
  beforeEach(() => {
    cleanup();
    localStorage.clear();
    localStorage.setItem(KEY, JSON.stringify(SAVED));
    global.fetch = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify(demoReport), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    ) as typeof fetch;
  });

  afterEach(() => {
    cleanup();
  });

  it('keeps saved items spared and in localStorage after the StrictMode effect re-run', async () => {
    render(
      <React.StrictMode>
        <App />
      </React.StrictMode>,
    );

    await userEvent.click(screen.getByRole('button', { name: /load demo graveyard/i }));

    const tombstones = () =>
      screen
        .getAllByRole('button')
        .filter((b) => (b.getAttribute('aria-label') ?? '').startsWith('Tombstone for'));

    await waitFor(() => {
      expect(tombstones().length).toBe(17);
    }, { timeout: 5000 });

    const spared = screen.getByRole('heading', { name: /Spared/ }).closest('section')!;
    for (const id of SAVED) {
      expect(within(spared).getAllByText(new RegExp(id)).length).toBeGreaterThan(0);
    }
    expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual(SAVED);
  }, 15000);
});
