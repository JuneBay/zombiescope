import { Finding } from '../types/report';
import { Tombstone, SizeLegend } from './Tombstone';
import { CostBanner } from './CostBanner';
import { FilterBar } from './FilterBar';
import { SortControl } from './SortControl';
import { MotionToggle } from './MotionToggle';
import { SoundToggle } from './SoundToggle';
import { applyFilters, sortFindings } from '../lib/filters';
import { computeTotalCost } from '../lib/costs';
import { FilterState, SortKey, ResurrectStore } from '../state/appReducer';
import styles from './GraveyardScene.module.css';

interface GraveyardSceneProps {
  findings: Finding[];
  filters: FilterState;
  sort: SortKey;
  resurrected: ResurrectStore;
  motionReduced: boolean;
  soundEnabled: boolean;
  onTombstoneOpen: (finding: Finding) => void;
  onResurrect: (displayId: string) => void;
  onUpdateFilters: (filters: FilterState) => void;
  onUpdateSort: (sort: SortKey) => void;
  onToggleMotion: (reduced: boolean) => void;
  onToggleSound: (enabled: boolean) => void;
}

export function GraveyardScene({
  findings,
  filters,
  sort,
  resurrected,
  motionReduced,
  soundEnabled,
  onTombstoneOpen,
  onResurrect,
  onUpdateFilters,
  onUpdateSort,
  onToggleMotion,
  onToggleSound,
}: GraveyardSceneProps) {
  const visibleFindings = sortFindings(applyFilters(findings, filters, resurrected), sort);
  const totalCost = computeTotalCost(visibleFindings);

  return (
    <div className={styles.graveyard}>
      {/* Night scene background */}
      <div className={styles.background}>
        <div className={styles.moon}></div>
        <div className={`${styles.fog} ${styles.fog1}`}></div>
        <div className={`${styles.fog} ${styles.fog2}`}></div>
        <div className={`${styles.fog} ${styles.fog3}`}></div>
      </div>

      {/* Scene content */}
      <div className={styles.content}>
        <CostBanner totalCost={totalCost} />

        <div className={styles.controls}>
          <div className={styles.filterSort}>
            <FilterBar
              findings={findings}
              filters={filters}
              onFiltersChange={onUpdateFilters}
            />
            <SortControl
              sort={sort}
              onSortChange={onUpdateSort}
            />
          </div>
          <div className={styles.toggles}>
            <MotionToggle
              motionReduced={motionReduced}
              onToggle={onToggleMotion}
            />
            <SoundToggle
              soundEnabled={soundEnabled}
              onToggle={onToggleSound}
            />
          </div>
        </div>

        <SizeLegend />

        <div className={styles.tombstoneGrid}>
          {visibleFindings.length === 0 ? (
            <div className={styles.emptyMessage}>
              <p>No tombstones match your filters.</p>
              <p className={styles.emptyHint}>Adjust the filters to see findings.</p>
            </div>
          ) : (
            visibleFindings.map((finding, index) => (
              <Tombstone
                key={`${finding.detector_id}:${finding.region}:${finding.display_id}:${index}`}
                finding={finding}
                onOpen={() => onTombstoneOpen(finding)}
                onResurrect={() => onResurrect(finding.display_id)}
              />
            ))
          )}
        </div>
      </div>
    </div>
  );
}
