import { Fragment } from 'react';
import { Finding, StoneSize, MossLevel } from '../types/report';
import { formatEpitaph } from '../lib/epitaph';
import { scaleStoneToCost, scaleAgeToMoss } from '../lib/costs';
import { hasKnownAge } from '../lib/findingText';
import styles from './Tombstone.module.css';

interface TombstoneProps {
  finding: Finding;
  onOpen: () => void;
  onResurrect: () => void;
}

/**
 * Splits a CloudFormation type such as "AWS::EC2::NatGateway" after each "::"
 * and before each capital that follows a lowercase letter or digit, so a
 * narrow stone wraps it as "AWS::EC2::" / "Nat" / "Gateway" instead of in the
 * middle of a word. The text content is unchanged (only <wbr> is added).
 */
export function typeLineBreakParts(resourceType: string): string[] {
  return resourceType.split(/(?<=::)|(?<=[a-z0-9])(?=[A-Z])/).filter((p) => p !== '');
}

export function Tombstone({ finding, onOpen, onResurrect }: TombstoneProps) {
  const epitaph = formatEpitaph(finding);
  const stoneSize = scaleStoneToCost(finding.monthly_cost_usd, 0, 1000);
  // Elastic IPs, load balancers and NAT gateways have no real age (age_days
  // is 0), so they get no moss level instead of always looking "Fresh".
  const ageKnown = hasKnownAge(finding);
  const mossLevel = ageKnown ? scaleAgeToMoss(finding.age_days) : null;

  const getSizeClass = (): string => {
    switch (stoneSize) {
      case StoneSize.Pebble:
        return styles.pebble;
      case StoneSize.Small:
        return styles.small;
      case StoneSize.Medium:
        return styles.medium;
      case StoneSize.Large:
        return styles.large;
      case StoneSize.Colossal:
        return styles.colossal;
      default:
        return styles.medium;
    }
  };

  const getMossClass = (): string => {
    if (mossLevel === null) return styles.ageUnknown;
    switch (mossLevel) {
      case MossLevel.Fresh:
        return styles.fresh;
      case MossLevel.Weathered:
        return styles.weathered;
      case MossLevel.Mossy:
        return styles.mossy;
      case MossLevel.Ancient:
        return styles.ancient;
      default:
        return styles.weathered;
    }
  };

  return (
    <div
      className={`${styles.tombstone} ${getSizeClass()} ${getMossClass()}`}
    >
      {/* The open action is its own button; the resurrect button is a sibling,
          so no button sits inside another interactive element. */}
      <button
        type="button"
        className={styles.stone}
        data-moss={mossLevel === null ? 'unknown' : MossLevel[mossLevel].toLowerCase()}
        onClick={onOpen}
        aria-label={`Tombstone for ${epitaph.resourceType} ${epitaph.displayId}`}
      >
        <span className={styles.epitaph}>
          <span className={styles.resourceType}>
            {typeLineBreakParts(epitaph.resourceType).map((part, i) => (
              <Fragment key={i}>
                {i > 0 && <wbr />}
                {part}
              </Fragment>
            ))}
          </span>
          <span className={styles.displayId}>{epitaph.displayId}</span>
          <span className={styles.region}>{epitaph.region}</span>
          <span className={styles.cost}>{epitaph.monthlyCost}</span>
        </span>
      </button>

      <div className={styles.resurrectContainer}>
        <button
          className={styles.resurrectBtn}
          onClick={onResurrect}
          aria-label={`Resurrect (mark intentionally alive) ${epitaph.displayId}`}
          title="Mark as intentionally alive"
        >
          ⛪
        </button>
        <div className={styles.resurrectLabel}>Resurrect (keep this resource)</div>
      </div>
    </div>
  );
}

/**
 * SizeLegend component displays the mapping of visual size ranges to cost ranges.
 * Feature: graveyard-ui, Requirement 5.2
 */
export function SizeLegend() {
  return (
    <div className={styles.legend}>
      <h3 className={styles.legendTitle}>Tombstone (unused resource) size guide</h3>
      <div className={styles.legendItems}>
        <div className={`${styles.legendItem} ${styles.pebbleItem}`}>
          <span className={styles.legendSize}>Pebble</span>
          <span className={styles.legendRange}>&lt; $5/month</span>
        </div>
        <div className={`${styles.legendItem} ${styles.smallItem}`}>
          <span className={styles.legendSize}>Small</span>
          <span className={styles.legendRange}>$5–$15/month</span>
        </div>
        <div className={`${styles.legendItem} ${styles.mediumItem}`}>
          <span className={styles.legendSize}>Medium</span>
          <span className={styles.legendRange}>$15–$40/month</span>
        </div>
        <div className={`${styles.legendItem} ${styles.largeItem}`}>
          <span className={styles.legendSize}>Large</span>
          <span className={styles.legendRange}>$40–$100/month</span>
        </div>
        <div className={`${styles.legendItem} ${styles.colossalItem}`}>
          <span className={styles.legendSize}>Colossal</span>
          <span className={styles.legendRange}>&ge; $100/month</span>
        </div>
      </div>
    </div>
  );
}
