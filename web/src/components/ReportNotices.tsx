import type { Meta } from '../types/report';
import styles from './ReportNotices.module.css';

interface ReportNoticesProps {
  meta: Meta;
  /** The built-in demo report has fake IDs, so it gets no "real IDs" warning. */
  isDemo?: boolean;
}

/**
 * Shows what the scan could not see (skipped regions, failed detectors) and
 * whether resource IDs are redacted. Renders nothing when there is nothing to say.
 */
export function ReportNotices({ meta, isDemo = false }: ReportNoticesProps) {
  const skipped = meta.regions_skipped ?? [];
  const failed = meta.detectors_failed ?? [];
  const showUnredacted = !meta.redacted && !isDemo;

  if (skipped.length === 0 && failed.length === 0 && !meta.redacted && !showUnredacted) {
    return null;
  }

  return (
    <section className={styles.notices} aria-label="Scan notices">
      {skipped.length > 0 && (
        <div className={styles.warning} role="status" data-testid="notice-regions-skipped">
          <h2 className={styles.title}>Regions skipped (not scanned)</h2>
          <p className={styles.text}>
            These regions were not scanned, so zombies in them are not shown in this graveyard.
          </p>
          <ul className={styles.list}>
            {skipped.map((s) => (
              <li key={`${s.region}|${s.reason}`}>
                <strong>{s.region}</strong>: {s.reason}
              </li>
            ))}
          </ul>
        </div>
      )}

      {failed.length > 0 && (
        <div className={styles.warning} role="status" data-testid="notice-detectors-failed">
          <h2 className={styles.title}>Checks that failed</h2>
          <p className={styles.text}>
            These checks did not finish, so zombies of that type may be missing for that region.
          </p>
          <ul className={styles.list}>
            {failed.map((d) => (
              <li key={`${d.region}|${d.detector_id}|${d.reason}`}>
                <strong>{d.region}</strong>, {d.detector_id}: {d.reason}
              </li>
            ))}
          </ul>
        </div>
      )}

      {showUnredacted && (
        <div className={styles.warning} role="status" data-testid="notice-unredacted">
          <h2 className={styles.title}>Report is not redacted</h2>
          <p className={styles.text}>
            This report contains real resource IDs and ARNs with the account number. Do not
            share or publish it.
          </p>
        </div>
      )}

      {meta.redacted && (
        <p className={styles.info} data-testid="notice-redacted">
          IDs are redacted; cleanup commands need the real IDs.
        </p>
      )}
    </section>
  );
}
