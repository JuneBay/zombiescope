// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SoundToggle } from '../SoundToggle';

/**
 * Test for task 12.2: SoundToggle unit tests
 * 
 * Requirements: REQ-GU-060
 * 
 * Tests:
 * - Toggle starts disabled
 * - Clicking it enables sound
 * - AudioContext is not created before first enable (mocked and counted)
 */
describe('SoundToggle', () => {
  let audioContextConstructorSpy: ReturnType<typeof vi.fn>;
  let mockAudioContext: any;

  beforeEach(() => {
    // Mock AudioContext constructor and track calls
    audioContextConstructorSpy = vi.fn();
    mockAudioContext = {
      currentTime: 0,
      createOscillator: vi.fn().mockReturnValue({
        connect: vi.fn().mockReturnThis(),
        frequency: { value: 0 },
        type: 'sine',
        start: vi.fn(),
        stop: vi.fn(),
      }),
      createGain: vi.fn().mockReturnValue({
        connect: vi.fn().mockReturnThis(),
        gain: {
          setValueAtTime: vi.fn(),
          linearRampToValueAtTime: vi.fn(),
        },
      }),
      destination: {},
    };

    audioContextConstructorSpy.mockReturnValue(mockAudioContext);

    // Replace global AudioContext
    (window as any).AudioContext = audioContextConstructorSpy;
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('toggle starts disabled', () => {
    const handleToggle = vi.fn();
    const { container } = render(<SoundToggle soundEnabled={false} onToggle={handleToggle} />);

    const checkbox = container.querySelector('input[type="checkbox"]') as HTMLInputElement;
    expect(checkbox.checked).toBe(false);
  });

  it('clicking toggle enables sound', async () => {
    const handleToggle = vi.fn();
    const user = await userEvent.setup();
    const { container } = render(<SoundToggle soundEnabled={false} onToggle={handleToggle} />);

    const checkbox = container.querySelector('input[type="checkbox"]') as HTMLInputElement;
    await user.click(checkbox);

    expect(handleToggle).toHaveBeenCalledWith(true);
  });

  it('no AudioContext created before first enable', () => {
    const handleToggle = vi.fn();
    render(<SoundToggle soundEnabled={false} onToggle={handleToggle} />);

    // AudioContext should not have been called on mount (soundEnabled is false)
    expect(audioContextConstructorSpy).not.toHaveBeenCalled();
  });

  it('AudioContext created when sound is enabled', () => {
    const handleToggle = vi.fn();
    const { rerender } = render(<SoundToggle soundEnabled={false} onToggle={handleToggle} />);

    // AudioContext not created yet
    expect(audioContextConstructorSpy).not.toHaveBeenCalled();

    // Re-render with soundEnabled=true
    rerender(<SoundToggle soundEnabled={true} onToggle={handleToggle} />);

    // Now AudioContext should have been created
    expect(audioContextConstructorSpy).toHaveBeenCalledTimes(1);
  });

  it('renders toggle with correct labels', () => {
    const handleToggle = vi.fn();
    const { container } = render(<SoundToggle soundEnabled={false} onToggle={handleToggle} />);

    // Check that the label contains both "Sound" and "(spooky tones)"
    const spans = container.querySelectorAll('span');
    let hasSound = false;
    let hasSpookyTones = false;
    
    spans.forEach(span => {
      const text = span.textContent || '';
      if (text.includes('Sound')) hasSound = true;
      if (text.includes('(spooky tones)')) hasSpookyTones = true;
    });
    
    expect(hasSound).toBe(true);
    expect(hasSpookyTones).toBe(true);
  });

  it('toggle is keyboard accessible', async () => {
    const handleToggle = vi.fn();
    const user = await userEvent.setup();
    const { container } = render(<SoundToggle soundEnabled={false} onToggle={handleToggle} />);

    const checkbox = container.querySelector('input[type="checkbox"]') as HTMLInputElement;
    checkbox.focus();
    expect(document.activeElement).toBe(checkbox);

    await user.keyboard('[Space]');
    expect(handleToggle).toHaveBeenCalledWith(true);
  });
});
