import { Fragment } from 'react';
import { Finding } from '../types/report';
import { ResurrectStore } from '../state/appReducer';
import { getTagCommand as getTagCommandText } from '../lib/findingText';
import styles from './SparedSection.module.css';

interface SparedSectionProps {
  findings: Finding[];
  resurrected: ResurrectStore;
  onUnresurrect: (displayId: string) => void;
}

export function SparedSection({
  findings,
  resurrected,
  onUnresurrect,
}: SparedSectionProps) {
  // Filter to only spared findings
  const sparedFindings = findings.filter((f) => resurrected.has(f.display_id));

  if (sparedFindings.length === 0) {
    return null;
  }

  const getTagCommand = (finding: Finding): string => getTagCommandText(finding);

  return (
    <>
      <section className={styles.sparedSection}>
        <h2 className={styles.heading}>
          Spared <span className={styles.plainLabel}>(intentionally alive)</span>
        </h2>

        <div className={styles.sparedList}>
          {sparedFindings.map((finding, index) => (
            <div
              key={`${finding.detector_id}:${finding.region}:${finding.display_id}:${index}`}
              className={styles.sparedItem}
            >
              <div className={styles.itemHeader}>
                <h3 className={styles.itemTitle}>
                  {/* Each part stays on one line ("eip-demo0004", not "eip-" / "demo0004"). */}
                  <span className={styles.titlePart}>{finding.resource_type}</span> -{' '}
                  <span className={styles.titlePart}>{finding.display_id}</span>
                </h3>
                <span className={styles.region}>{finding.region}</span>
              </div>

              <div className={styles.tagSection}>
                <p className={styles.tagLabel}>
                  Tag command <span className={styles.plainLabel}>(mark in AWS)</span>:
                </p>
                <code className={styles.tagCode}>
                  {/* One span per token so the command wraps only at its spaces,
                      not after a hyphen ("vol-" / "demo0001", "--" / "region"). */}
                  {getTagCommand(finding)
                    .split(' ')
                    .map((token, i) => (
                      <Fragment key={i}>
                        {i > 0 && ' '}
                        <span className={styles.tagToken}>{token}</span>
                      </Fragment>
                    ))}
                </code>
              </div>

              <button
                className={styles.unresurrectButton}
                onClick={() => onUnresurrect(finding.display_id)}
              >
                Return to graveyard
              </button>
            </div>
          ))}
        </div>
      </section>
      <div className={styles.pageEnd} aria-hidden="true" />
    </>
  );
}
