import { Finding } from '../types/report';
import { ResurrectStore } from '../state/appReducer';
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

  const getTagCommand = (finding: Finding): string => {
    // For EC2 resources, return the ec2 create-tags command
    if (finding.resource_type.includes('EC2') || finding.resource_type === 'aws:ec2:instance') {
      return `aws ec2 create-tags --resources ${finding.display_id} --tags Key=zombiescope:ignore,Value=true`;
    }
    // For other resource types, return a generic comment
    return `# Tag ${finding.display_id} with Key=zombiescope:ignore,Value=true`;
  };

  return (
    <section className={styles.sparedSection}>
      <h2 className={styles.heading}>
        Spared <span className={styles.plainLabel}>(intentionally alive)</span>
      </h2>

      <div className={styles.sparedList}>
        {sparedFindings.map((finding) => (
          <div key={finding.display_id} className={styles.sparedItem}>
            <div className={styles.itemHeader}>
              <h3 className={styles.itemTitle}>
                {finding.resource_type} - {finding.display_id}
              </h3>
              <span className={styles.region}>{finding.region}</span>
            </div>

            <div className={styles.tagSection}>
              <p className={styles.tagLabel}>
                Tag command <span className={styles.plainLabel}>(mark in AWS)</span>:
              </p>
              <code className={styles.tagCode}>{getTagCommand(finding)}</code>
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
  );
}
