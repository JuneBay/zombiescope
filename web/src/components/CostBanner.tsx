import styles from './CostBanner.module.css';

interface CostBannerProps {
  totalCost: number;
}

export function CostBanner({ totalCost }: CostBannerProps) {
  return (
    <div className={styles.banner}>
      <div className={styles.costDisplay}>
        <span className={styles.label}>Monthly haunting cost (total estimate)</span>
        <span className={styles.amount}>${totalCost.toFixed(2)}</span>
        <span className={styles.disclaimer}>Costs are estimates</span>
      </div>
    </div>
  );
}
