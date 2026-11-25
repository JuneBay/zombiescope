import { Finding } from '../types/report';
import { FilterState } from '../state/appReducer';
import styles from './FilterBar.module.css';

interface FilterBarProps {
  findings: Finding[];
  filters: FilterState;
  onFiltersChange: (filters: FilterState) => void;
}

export function FilterBar({ findings, filters, onFiltersChange }: FilterBarProps) {
  // Extract unique regions and resource types from findings
  const uniqueRegions = Array.from(new Set(findings.map((f) => f.region))).sort();
  const uniqueResourceTypes = Array.from(new Set(findings.map((f) => f.resource_type))).sort();

  const handleRegionChange = (region: string) => {
    const newRegions = filters.regions.includes(region)
      ? filters.regions.filter((r) => r !== region)
      : [...filters.regions, region];
    onFiltersChange({ ...filters, regions: newRegions });
  };

  const handleResourceTypeChange = (resourceType: string) => {
    const newResourceTypes = filters.resourceTypes.includes(resourceType)
      ? filters.resourceTypes.filter((r) => r !== resourceType)
      : [...filters.resourceTypes, resourceType];
    onFiltersChange({ ...filters, resourceTypes: newResourceTypes });
  };

  const handleMinCostChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.value === '' ? null : parseFloat(e.target.value);
    onFiltersChange({
      ...filters,
      minCostUsd: value !== null && !isNaN(value) ? value : null,
    });
  };

  const handleMaxCostChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.value === '' ? null : parseFloat(e.target.value);
    onFiltersChange({
      ...filters,
      maxCostUsd: value !== null && !isNaN(value) ? value : null,
    });
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      if (e.target instanceof HTMLInputElement && e.target.type === 'checkbox') {
        (e.target as HTMLInputElement).click();
        e.preventDefault();
      }
    }
  };

  return (
    <div className={styles.filterBar}>
      {/* Region filter */}
      <div className={styles.filterSection}>
        <h4 className={styles.sectionTitle}>Region</h4>
        <div className={styles.optionsList} role="group">
          {uniqueRegions.map((region) => (
            <label key={region} className={styles.checkboxLabel}>
              <input
                type="checkbox"
                checked={filters.regions.includes(region)}
                onChange={() => handleRegionChange(region)}
                onKeyDown={handleKeyDown}
              />
              <span>{region}</span>
            </label>
          ))}
        </div>
      </div>

      {/* Resource type filter */}
      <div className={styles.filterSection}>
        <h4 className={styles.sectionTitle}>Resource type</h4>
        <div className={styles.optionsList} role="group">
          {uniqueResourceTypes.map((resourceType) => (
            <label key={resourceType} className={styles.checkboxLabel}>
              <input
                type="checkbox"
                checked={filters.resourceTypes.includes(resourceType)}
                onChange={() => handleResourceTypeChange(resourceType)}
                onKeyDown={handleKeyDown}
              />
              <span>{resourceType}</span>
            </label>
          ))}
        </div>
      </div>

      {/* Cost range filter */}
      <div className={styles.filterSection}>
        <h4 className={styles.sectionTitle}>Monthly cost (USD)</h4>
        <div className={styles.costInputs}>
          <label className={styles.costLabel}>
            <span>Min:</span>
            <input
              type="number"
              min="0"
              step="0.01"
              value={filters.minCostUsd ?? ''}
              onChange={handleMinCostChange}
              placeholder="0"
              className={styles.costInput}
            />
          </label>
          <label className={styles.costLabel}>
            <span>Max:</span>
            <input
              type="number"
              min="0"
              step="0.01"
              value={filters.maxCostUsd ?? ''}
              onChange={handleMaxCostChange}
              placeholder="∞"
              className={styles.costInput}
            />
          </label>
        </div>
      </div>
    </div>
  );
}
