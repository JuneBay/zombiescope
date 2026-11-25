import { useEffect } from 'react';
import styles from './SoundToggle.module.css';

interface SoundToggleProps {
  soundEnabled: boolean;
  onToggle: (enabled: boolean) => void;
}

/**
 * SoundToggle component for enabling/disabling spooky sound effects.
 * Creates an AudioContext lazily only when sound is first enabled (never on page load).
 * Plays short synthesised tones using Web Audio API when tombstones are activated.
 *
 * Requirements: REQ-GU-060
 */
// One shared AudioContext for the whole page; browsers cap how many can exist.
let sharedContext: AudioContext | null = null;

function getAudioContext(): AudioContext {
  if (!sharedContext) {
    sharedContext = new (window.AudioContext || (window as any).webkitAudioContext)();
  }
  return sharedContext;
}

export function SoundToggle({ soundEnabled, onToggle }: SoundToggleProps) {
  useEffect(() => {
    // Create the AudioContext only when sound is enabled, never on page load
    if (soundEnabled) {
      try {
        playTone(getAudioContext());
      } catch {
        // Audio is optional; ignore failures
      }
    }
  }, [soundEnabled]);

  const handleToggle = (e: React.ChangeEvent<HTMLInputElement>) => {
    onToggle(e.target.checked);
  };

  return (
    <label className={styles.container}>
      <input
        type="checkbox"
        checked={soundEnabled}
        onChange={handleToggle}
        className={styles.checkbox}
      />
      <span className={styles.label}>
        Sound <span className={styles.plainLabel}>(spooky tones)</span>
      </span>
    </label>
  );
}

/**
 * Play a short synthesised tone using Web Audio API.
 * Duration under 300ms, low volume, non-disruptive.
 */
function playTone(audioContext: AudioContext): void {
  try {
    const now = audioContext.currentTime;
    const duration = 0.2; // 200ms
    const frequency = 400; // Hz, a mid-range tone
    const volume = 0.1; // 10% volume, low and non-intrusive

    // Create oscillator for the tone
    const oscillator = audioContext.createOscillator();
    const gainNode = audioContext.createGain();

    oscillator.connect(gainNode);
    gainNode.connect(audioContext.destination);

    oscillator.frequency.value = frequency;
    oscillator.type = 'sine';

    // Fade in and out to avoid clicks
    gainNode.gain.setValueAtTime(0, now);
    gainNode.gain.linearRampToValueAtTime(volume, now + 0.05);
    gainNode.gain.linearRampToValueAtTime(0, now + duration);

    oscillator.start(now);
    oscillator.stop(now + duration);
  } catch {
    // Silently fail if audio context is not available or permission denied
  }
}

/**
 * Play a tone when a tombstone is activated.
 * Call this from Tombstone component when sound is enabled.
 */
export function playActivationTone(soundEnabled: boolean): void {
  if (!soundEnabled) return;

  try {
    playTone(getAudioContext());
  } catch {
    // Silently fail
  }
}
