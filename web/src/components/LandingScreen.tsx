import { useRef, useState } from 'react';
import styles from './LandingScreen.module.css';

interface LandingScreenProps {
  onLoadDemo: () => void;
  onLoadFile: (file: File) => void;
  parseError: string | null;
}

/** True when the file name ends in .json, in any letter case (report.JSON is fine). */
export function isJsonFileName(name: string): boolean {
  return name.toLowerCase().endsWith('.json');
}

export const NOT_JSON_MESSAGE =
  'That file is not a .json file. Choose the report.json file that the scanner wrote.';

export function LandingScreen({
  onLoadDemo,
  onLoadFile,
  parseError,
}: LandingScreenProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const dropZoneRef = useRef<HTMLDivElement>(null);
  const [fileTypeError, setFileTypeError] = useState<string | null>(null);

  const handleFileSelect = (file: File) => {
    if (isJsonFileName(file.name)) {
      setFileTypeError(null);
      onLoadFile(file);
    } else {
      setFileTypeError(`${NOT_JSON_MESSAGE} (You chose "${file.name}".)`);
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

      {fileTypeError && (
        <div className={styles.errorMessage} role="alert">
          {fileTypeError}
        </div>
      )}

      {!fileTypeError && parseError && (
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
            accept=".json,.JSON,application/json"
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
