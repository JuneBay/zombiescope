// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, within, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../../App';
import { parseReport } from '../../lib/parser';
import demoReport from '../../../public/demo/report.json';

const REDACTED_LINE = 'IDs are redacted; cleanup commands need the real IDs.';

async function loadReportWithMeta(meta: Record<string, unknown>) {
  const report = { ...demoReport, meta: { ...demoReport.meta, ...meta } };
  global.fetch = vi.fn(() =>
    Promise.resolve(
      new Response(JSON.stringify(report), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    ),
  ) as typeof fetch;
  render(<App />);
  await userEvent.click(screen.getByRole('button', { name: /load demo graveyard/i }));
  await screen.findByText(/Monthly haunting cost/);
}

describe('report meta notices', () => {
  beforeEach(() => {
    cleanup();
    localStorage.clear();
  });
  afterEach(() => cleanup());

  it('shows nothing extra for a clean, unredacted report (the demo)', async () => {
    await loadReportWithMeta({});
    expect(screen.queryByLabelText('Scan notices')).toBeNull();
    expect(screen.queryByText(REDACTED_LINE)).toBeNull();
  });

  it('lists each skipped region with its reason', async () => {
    await loadReportWithMeta({
      regions_skipped: [
        { region: 'eu-north-1', reason: 'access denied (AccessDenied)' },
        { region: 'me-south-1', reason: 'region not enabled for this account (OptInRequired)' },
      ],
    });
    const box = screen.getByTestId('notice-regions-skipped');
    expect(within(box).getByText(/Regions skipped/)).toBeTruthy();
    const items = within(box).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toBe('eu-north-1: access denied (AccessDenied)');
    expect(items[1].textContent).toBe(
      'me-south-1: region not enabled for this account (OptInRequired)',
    );
    expect(screen.queryByTestId('notice-detectors-failed')).toBeNull();
  });

  it('lists failed detectors with region, detector and reason', async () => {
    await loadReportWithMeta({
      detectors_failed: [
        { region: 'us-east-1', detector_id: 'nat_gateway', reason: 'ClientError InternalError' },
        { region: 'eu-west-1', detector_id: 'load_balancer', reason: 'ValueError' },
      ],
    });
    const box = screen.getByTestId('notice-detectors-failed');
    const items = within(box).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toBe('us-east-1, nat_gateway: ClientError InternalError');
    expect(items[1].textContent).toBe('eu-west-1, load_balancer: ValueError');
    expect(screen.queryByTestId('notice-regions-skipped')).toBeNull();
  });

  it('shows the redaction line when meta.redacted is true', async () => {
    await loadReportWithMeta({ redacted: true });
    expect(screen.getByText(REDACTED_LINE)).toBeTruthy();
  });

  it('shows all three notices together', async () => {
    await loadReportWithMeta({
      redacted: true,
      regions_skipped: [{ region: 'af-south-1', reason: 'access denied (AccessDenied)' }],
      detectors_failed: [
        { region: 'us-east-1', detector_id: 'orphan_snapshot', reason: 'ReadTimeoutError' },
      ],
    });
    expect(screen.getByTestId('notice-regions-skipped')).toBeTruthy();
    expect(screen.getByTestId('notice-detectors-failed')).toBeTruthy();
    expect(screen.getByTestId('notice-redacted').textContent).toBe(REDACTED_LINE);
  });
});

describe('parser accepts the optional meta.detectors_failed', () => {
  const withMeta = (extra: unknown) =>
    JSON.stringify({ ...demoReport, meta: { ...demoReport.meta, detectors_failed: extra } });

  it('accepts a valid list and an empty list', () => {
    const ok = parseReport(
      withMeta([{ region: 'us-east-1', detector_id: 'nat_gateway', reason: 'ValueError' }]),
    );
    expect(ok.ok).toBe(true);
    if (ok.ok) expect(ok.report.meta.detectors_failed?.[0].detector_id).toBe('nat_gateway');
    expect(parseReport(withMeta([])).ok).toBe(true);
  });

  it('still accepts a report without the field', () => {
    expect(parseReport(JSON.stringify(demoReport)).ok).toBe(true);
  });

  it('rejects an entry with a missing field', () => {
    expect(parseReport(withMeta([{ region: 'us-east-1' }])).ok).toBe(false);
  });
});
