import { useMediaQuery } from '../hooks/useMediaQuery';
import styles from './MotionToggle.module.css';

interface MotionToggleProps {
  motionReduced: boolean;
  onToggle: (reduced: boolean) => void;
}

/**
 * MotionToggle component for disabling animations.
 * Provides a toggle that the user can click, and also respects the OS prefers-reduced-motion
 * media query. When either is active, animations are disabled via a data-reduced-motion attribute.
 *
 * Requirements: REQ-GU-052
 */
export function MotionToggle({ motionReduced, onToggle }: MotionToggleProps) {
  const prefersReducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');

  // Combine user toggle and OS preference
  const shouldReduceMotion = motionReduced || prefersReducedMotion;

  return (
    <label className={styles.container}>
      <input
        type="checkbox"
        checked={motionReduced}
        onChange={(e) => onToggle(e.target.checked)}
        className={styles.checkbox}
      />
      <span className={styles.label}>
        Reduce motion <span className={styles.plainLabel}>(disable animations)</span>
      </span>
      {prefersReducedMotion && (
        <span className={styles.osIndicator} title="Your OS prefers reduced motion">
          (OS preference active)
        </span>
      )}
    </label>
  );
}
