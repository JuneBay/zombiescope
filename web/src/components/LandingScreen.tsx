import { useRef } from 'react';
import styles from './LandingScreen.module.css';

interface LandingScreenProps {
  onLoadDemo: () => void;
  onLoadFile: (file: File) => void;
  parseError: string | null;
}

export function LandingScreen({
  onLoadDemo,
  onLoadFile,
  parseError,
}: LandingScreenProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const dropZoneRef = useRef<HTMLDivElement>(null);

  const handleFileSelect = (file: File) => {
    if (file.name.endsWith('.json')) {
      onLoadFile(file);
    }
  };

  const handleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.currentTarget.files;
    if (files && files[0]) {
      handleFileSelect(files[0]);
    }
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const files = e.dataTransfer.files;
    if (files && files[0]) {
      handleFileSelect(files[0]);
    }
  };

  const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
  };

  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    // Clicks dispatched on the (hidden) input itself bubble up here; ignore them.
    if (e.target === fileInputRef.current) return;
    fileInputRef.current?.click();
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fileInputRef.current?.click();
    }
  };

  return (
    <div className={styles.container}>
      <h1 className={styles.heading}>Enter the graveyard</h1>

      {parseError && (
        <div className={styles.errorMessage} role="alert">
          {parseError}
        </div>
      )}

      <div className={styles.buttonGroup}>
        <button className={styles.button} onClick={onLoadDemo}>
          Load demo graveyard
        </button>

        <div className={styles.orSeparator}>or</div>

        <div
          ref={dropZoneRef}
          className={styles.dropZone}
          onDrop={handleDrop}
          onDragOver={handleDragOver}
          onClick={handleClick}
          onKeyDown={handleKeyDown}
          tabIndex={0}
          role="button"
          aria-label="Drop zone for loading your own report"
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".json"
            onChange={handleInputChange}
            className={styles.fileInput}
            aria-label="Select JSON report file"
          />
          <p>Load your own report</p>
          <p className={styles.dropHint}>Drag and drop a .json file here</p>
        </div>
      </div>
    </div>
  );
}
