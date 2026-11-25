import { SortKey } from '../state/appReducer';
import styles from './SortControl.module.css';

interface SortControlProps {
  sort: SortKey;
  onSortChange: (sort: SortKey) => void;
}

export function SortControl({ sort, onSortChange }: SortControlProps) {
  const handleChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    onSortChange(e.target.value as SortKey);
  };

  return (
    <div className={styles.sortControl}>
      <label htmlFor="sort-select" className={styles.label}>
        Sort by:
      </label>
      <select
        id="sort-select"
        value={sort}
        onChange={handleChange}
        className={styles.select}
      >
        <option value="cost_desc">Cost (highest first)</option>
        <option value="age_desc">Age (oldest first)</option>
      </select>
    </div>
  );
}
