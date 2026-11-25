import { useEffect, useRef } from 'react';
import { Finding } from '../types/report';
import { formatEpitaph } from '../lib/epitaph';
import styles from './CoronerPanel.module.css';

interface CoronerPanelProps {
  finding: Finding;
  onClose: () => void;
  onResurrect: (displayId: string) => void;
  onResurrectKey?: string;
}

export function CoronerPanel({
  finding,
  onClose,
  onResurrect,
  onResurrectKey = 'Escape',
}: CoronerPanelProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const previousActiveElement = useRef<HTMLElement | null>(null);

  useEffect(() => {
    // Store the previously focused element
    previousActiveElement.current = document.activeElement as HTMLElement;

    // Move focus into the panel (focus close button first)
    closeButtonRef.current?.focus();

    // Handle keyboard events
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === onResurrectKey) {
        e.preventDefault();
        onClose();
      }

      // Trap focus within panel
      if (e.key === 'Tab') {
        const focusableElements = panelRef.current?.querySelectorAll(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        if (!focusableElements || focusableElements.length === 0) return;

        const focusArray = Array.from(focusableElements) as HTMLElement[];
        const currentFocus = document.activeElement;
        const currentIndex = focusArray.indexOf(currentFocus as HTMLElement);

        if (e.shiftKey) {
          // Shift+Tab
          if (currentIndex <= 0) {
            e.preventDefault();
            focusArray[focusArray.length - 1].focus();
          }
        } else {
          // Tab
          if (currentIndex >= focusArray.length - 1) {
            e.preventDefault();
            focusArray[0].focus();
          }
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      // Return focus to the tombstone that opened the panel
      if (previousActiveElement.current) {
        previousActiveElement.current.focus();
      }
    };
  }, [onClose, onResurrectKey]);

  const epitaph = formatEpitaph(finding);
  const hasCoroner = finding.coroner !== null;

  const copyToClipboard = () => {
    navigator.clipboard.writeText(finding.exorcism_plan).catch(() => {
      // Silent fallback
    });
  };

  const getTagCommand = (): string => {
    // For EC2 resources, return the ec2 create-tags command
    if (finding.resource_type.includes('EC2') || finding.resource_type === 'aws:ec2:instance') {
      return `aws ec2 create-tags --resources ${finding.display_id} --tags Key=zombiescope:ignore,Value=true`;
    }
    // For other resource types, return a generic comment
    return `# Tag ${finding.display_id} with Key=zombiescope:ignore,Value=true`;
  };

  return (
    <div className={styles.overlay} onClick={onClose} role="presentation">
      <div
        className={styles.panel}
        onClick={(e) => e.stopPropagation()}
        ref={panelRef}
        role="dialog"
        aria-labelledby="panel-title"
      >
        <div className={styles.header}>
          <h2 id="panel-title" className={styles.title}>
            Coroner's report <span className={styles.plainLabel}>(details)</span>: {epitaph.displayId}
          </h2>
          <button
            ref={closeButtonRef}
            className={styles.closeButton}
            onClick={onClose}
            aria-label="Close panel"
            title="Press Escape to close"
          >
            ✕
          </button>
        </div>

        <div className={styles.content}>
          {/* Finding summary */}
          <div className={styles.section}>
            <h3 className={styles.sectionTitle}>Finding details</h3>
            <dl className={styles.details}>
              <dt>Type:</dt>
              <dd>{epitaph.resourceType}</dd>
              <dt>Region:</dt>
              <dd>{epitaph.region}</dd>
              <dt>Monthly cost:</dt>
              <dd>{epitaph.monthlyCost}</dd>
              <dt>Age:</dt>
              <dd>{finding.age_days} days</dd>
            </dl>
          </div>

          {/* Coroner section */}
          {hasCoroner && (
            <div className={styles.section}>
              <h3 className={styles.sectionTitle}>Coroner's assessment</h3>
              {finding.coroner?.cause_of_death && (
                <div className={styles.subsection}>
                  <h4 className={styles.subsectionTitle}>Cause of death</h4>
                  <p>{finding.coroner.cause_of_death}</p>
                </div>
              )}
              {finding.coroner?.risk && (
                <div className={styles.subsection}>
                  <h4 className={styles.subsectionTitle}>Risk</h4>
                  <p>{finding.coroner.risk}</p>
                </div>
              )}
              {finding.coroner?.check_first && finding.coroner.check_first.length > 0 && (
                <div className={styles.subsection}>
                  <h4 className={styles.subsectionTitle}>Check first</h4>
                  <ul className={styles.list}>
                    {finding.coroner.check_first.map((item, idx) => (
                      <li key={idx}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}

          {!hasCoroner && (
            <div className={styles.section}>
              <p className={styles.noCoroner}>No coroner report available.</p>
            </div>
          )}

          {/* Evidence section — always shown, comes from scanner */}
          {finding.evidence && finding.evidence.length > 0 && (
            <div className={styles.section}>
              <h3 className={styles.sectionTitle}>Evidence</h3>
              <ul className={styles.list}>
                {finding.evidence.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Exorcism plan section */}
          <div className={styles.section}>
            <h3 className={styles.sectionTitle}>
              Exorcism plan <span className={styles.plainLabel}>(cleanup script)</span>
            </h3>
            <p className={styles.reviewNotice}>
              ⚠️ Review before running — this app never runs anything
            </p>
            <div className={styles.codeContainer}>
              <code className={styles.code}>{finding.exorcism_plan}</code>
            </div>
            <button className={styles.copyButton} onClick={copyToClipboard}>
              Copy to clipboard
            </button>
          </div>

          {/* Resurrect section */}
          <div className={styles.section}>
            <h3 className={styles.sectionTitle}>
              Resurrect <span className={styles.plainLabel}>(mark intentionally alive)</span>
            </h3>
            <p className={styles.sectionDescription}>
              Tag this resource so it won't appear in future graveyards:
            </p>
            <div className={styles.tagContainer}>
              <code className={styles.tagCode}>{getTagCommand()}</code>
            </div>
            <button
              className={styles.resurrectButton}
              onClick={() => onResurrect(finding.display_id)}
            >
              Mark as intentionally alive
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
