// @vitest-environment jsdom
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Tombstone } from '../Tombstone';
import { CoronerPanel } from '../CoronerPanel';
import { ReportNotices } from '../ReportNotices';
import demoReport from '../../../public/demo/report.json';
import type { Finding, Meta } from '../../types/report';

const findings = demoReport.findings as unknown as Finding[];
const meta = demoReport.meta as unknown as Meta;

afterEach(() => cleanup());

describe('tombstone markup (review 8, item 10)', () => {
  it('no element with role=button contains another button', () => {
    const { container } = render(
      <div>
        {findings.map((f) => (
          <Tombstone key={f.display_id} finding={f} onOpen={() => {}} onResurrect={() => {}} />
        ))}
      </div>,
    );
    const roleButtons = container.querySelectorAll('[role="button"], button');
    expect(roleButtons.length).toBeGreaterThan(0);
    for (const el of Array.from(roleButtons)) {
      expect(el.querySelector('button, [role="button"]')).toBeNull();
    }
  });

  it('opens with a click and with the keyboard on the open button', async () => {
    const onOpen = vi.fn();
    const onResurrect = vi.fn();
    render(<Tombstone finding={findings[0]} onOpen={onOpen} onResurrect={onResurrect} />);
    const open = screen.getByRole('button', { name: /^Tombstone for / });
    await userEvent.click(open);
    expect(onOpen).toHaveBeenCalledTimes(1);
    open.focus();
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard(' ');
    expect(onOpen).toHaveBeenCalledTimes(3);
    expect(onResurrect).not.toHaveBeenCalled();
  });

  it('the resurrect button does not open the panel', async () => {
    const onOpen = vi.fn();
    const onResurrect = vi.fn();
    render(<Tombstone finding={findings[0]} onOpen={onOpen} onResurrect={onResurrect} />);
    await userEvent.click(screen.getByRole('button', { name: /^Resurrect/ }));
    expect(onResurrect).toHaveBeenCalledTimes(1);
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('focus order is the open button, then the resurrect button', async () => {
    render(<Tombstone finding={findings[0]} onOpen={() => {}} onResurrect={() => {}} />);
    await userEvent.tab();
    expect(document.activeElement?.getAttribute('aria-label')).toMatch(/^Tombstone for /);
    await userEvent.tab();
    expect(document.activeElement?.getAttribute('aria-label')).toMatch(/^Resurrect/);
  });
});

describe('coroner panel closeKey (review 8, item 11)', () => {
  it('closes on Escape by default', () => {
    const onClose = vi.fn();
    render(<CoronerPanel finding={findings[0]} onClose={onClose} onResurrect={() => {}} />);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closes on the key given as closeKey', () => {
    const onClose = vi.fn();
    render(
      <CoronerPanel
        finding={findings[0]}
        onClose={onClose}
        onResurrect={() => {}}
        closeKey="q"
      />,
    );
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'q' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe('unredacted report notice (review 8, item 7)', () => {
  it('shows a notice when meta.redacted is false', () => {
    render(<ReportNotices meta={{ ...meta, redacted: false }} />);
    const box = screen.getByTestId('notice-unredacted');
    expect(box.textContent).toMatch(/real resource IDs and ARNs/);
    expect(box.textContent).toMatch(/Do not share/);
    expect(screen.queryByTestId('notice-redacted')).toBeNull();
  });

  it('shows no unredacted notice when meta.redacted is true', () => {
    render(<ReportNotices meta={{ ...meta, redacted: true }} />);
    expect(screen.queryByTestId('notice-unredacted')).toBeNull();
    expect(screen.getByTestId('notice-redacted')).toBeTruthy();
  });

  it('shows no unredacted notice for the built-in demo', () => {
    const { container } = render(<ReportNotices meta={{ ...meta, redacted: false }} isDemo />);
    expect(screen.queryByTestId('notice-unredacted')).toBeNull();
    expect(container.firstChild).toBeNull();
  });
});
