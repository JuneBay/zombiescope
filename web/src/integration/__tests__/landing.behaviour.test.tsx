// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../../App';
import demoReport from '../../../public/demo/report.json';

describe('Landing screen behaviour', () => {
  beforeEach(() => {
    cleanup();
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    cleanup();
  });

  it('clicking the drop zone with the mouse calls click() on the hidden file input', async () => {
    const clickSpy = vi.spyOn(HTMLInputElement.prototype, 'click');
    render(<App />);

    const dropZone = screen.getByRole('button', { name: /drop zone for loading your own report/i });
    await userEvent.click(dropZone);

    expect(clickSpy).toHaveBeenCalledTimes(1);
    const input = clickSpy.mock.instances[0] as unknown as HTMLInputElement;
    expect(input.type).toBe('file');
  });

  it('a schema-invalid JSON file shows the parser message with the field name and no tombstones', async () => {
    const { schema_version: _removed, ...withoutVersion } = demoReport as Record<string, unknown>;
    expect(_removed).toBeDefined();
    const file = new File([JSON.stringify(withoutVersion)], 'bad.json', { type: 'application/json' });

    render(<App />);
    const input = screen.getByLabelText('Select JSON report file') as HTMLInputElement;
    await userEvent.upload(input, file);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('schema_version');
    expect(alert.textContent).toMatch(/This report is not valid/);
    expect(screen.getByRole('heading', { name: /enter the graveyard/i })).toBeTruthy();
    const tombstones = screen
      .queryAllByRole('button')
      .filter((b) => (b.getAttribute('aria-label') ?? '').startsWith('Tombstone for'));
    expect(tombstones.length).toBe(0);
  });

  it('still renders the landing screen when localStorage.getItem throws', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage blocked');
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /enter the graveyard/i })).toBeTruthy();
    });
    expect(screen.getByRole('button', { name: /load demo graveyard/i })).toBeTruthy();
  });
});
