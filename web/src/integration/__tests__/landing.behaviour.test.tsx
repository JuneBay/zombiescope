// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../../App';
import { isJsonFileName } from '../../components/LandingScreen';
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

  function tombstoneCount(): number {
    return screen
      .queryAllByRole('button')
      .filter((b) => (b.getAttribute('aria-label') ?? '').startsWith('Tombstone for')).length;
  }

  it('dropping a file that is not .json shows a plain message on the landing screen', async () => {
    render(<App />);
    const dropZone = screen.getByRole('button', { name: /drop zone for loading your own report/i });
    const file = new File(['hello'], 'notes.txt', { type: 'text/plain' });
    fireEvent.drop(dropZone, { dataTransfer: { files: [file] } });

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('not a .json file');
    expect(alert.textContent).toContain('notes.txt');
    expect(screen.getByRole('heading', { name: /enter the graveyard/i })).toBeTruthy();
    expect(tombstoneCount()).toBe(0);
  });

  it('choosing a file that is not .json shows a plain message', async () => {
    render(<App />);
    const input = screen.getByLabelText('Select JSON report file') as HTMLInputElement;
    const file = new File(['%PDF'], 'report.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [file] } });

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('not a .json file');
    expect(alert.textContent).toContain('report.pdf');
  });

  it('accepts an upper-case .JSON file name and renders the graveyard', async () => {
    render(<App />);
    const dropZone = screen.getByRole('button', { name: /drop zone for loading your own report/i });
    const file = new File([JSON.stringify(demoReport)], 'REPORT.JSON', { type: 'application/json' });
    fireEvent.drop(dropZone, { dataTransfer: { files: [file] } });

    await waitFor(() => {
      expect(tombstoneCount()).toBe(demoReport.findings.length);
    }, { timeout: 5000 });
    expect(screen.queryByText(/not a \.json file/)).toBeNull();
  });

  it('isJsonFileName is case-insensitive and rejects other extensions', () => {
    expect(isJsonFileName('report.json')).toBe(true);
    expect(isJsonFileName('report.JSON')).toBe(true);
    expect(isJsonFileName('Report.Json')).toBe(true);
    expect(isJsonFileName('report.json.txt')).toBe(false);
    expect(isJsonFileName('report')).toBe(false);
  });
});
