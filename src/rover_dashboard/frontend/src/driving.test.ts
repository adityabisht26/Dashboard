import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DRIVE_CODES, KeyReporter, keyAction, type DriveKey } from './driving';

describe('the drive keys', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('reports a key at once and then ten times a second while it is down', () => {
    const sent: DriveKey[][] = [];
    const keys = new KeyReporter((held) => sent.push(held));
    keys.down('forward');
    expect(sent).toEqual([['forward']]);
    vi.advanceTimersByTime(1000);
    expect(sent.length).toBe(11);
    keys.down('forward'); // the keyboard's own repeat changes nothing
    expect(sent.length).toBe(11);
  });

  it('reports every change, and stops reporting after the last key is let go', () => {
    const sent: DriveKey[][] = [];
    const keys = new KeyReporter((held) => sent.push(held));
    keys.down('forward');
    keys.down('left');
    keys.down('boost');
    expect(sent).toEqual([['forward'], ['forward', 'left'], ['boost', 'forward', 'left']]);
    keys.up('forward');
    keys.up('boost');
    keys.up('left');
    expect(sent.slice(3)).toEqual([['boost', 'left'], ['left'], []]);
    vi.advanceTimersByTime(2000);
    expect(sent.length).toBe(6);
    keys.up('left'); // a key that is not down
    expect(sent.length).toBe(6);
  });

  it('lets go of everything when the page loses the keyboard', () => {
    const sent: DriveKey[][] = [];
    const keys = new KeyReporter((held) => sent.push(held));
    keys.releaseAll(); // nothing held: nothing to say
    expect(sent).toEqual([]);
    keys.down('right');
    keys.down('reverse');
    keys.releaseAll();
    expect(sent[sent.length - 1]).toEqual([]);
    const count = sent.length;
    vi.advanceTimersByTime(1000);
    expect(sent.length).toBe(count);
  });

  it('reads the keys by their place, as rover_control does', () => {
    expect(DRIVE_CODES.KeyW).toBe('forward');
    expect(DRIVE_CODES.ArrowDown).toBe('reverse');
    expect(DRIVE_CODES.KeyA).toBe('left');
    expect(DRIVE_CODES.ArrowRight).toBe('right');
    expect(DRIVE_CODES.ShiftRight).toBe('boost');
    expect(DRIVE_CODES.KeyX).toBeUndefined();
  });

  it('turns the other keys into arming, speed levels, full screen and the map', () => {
    expect(keyAction('KeyR', false, 3, 5)).toEqual({ t: 'arm', on: true });
    expect(keyAction('KeyR', true, 3, 5)).toEqual({ t: 'arm', on: false });
    expect(keyAction('Space', false, 3, 5)).toEqual({ t: 'arm', on: false });
    expect(keyAction('KeyQ', true, 3, 5)).toEqual({ t: 'speed', level: 2 });
    expect(keyAction('KeyQ', true, 1, 5)).toBeNull();
    expect(keyAction('KeyE', true, 5, 5)).toBeNull();
    expect(keyAction('KeyE', true, 4, 5)).toEqual({ t: 'speed', level: 5 });
    expect(keyAction('Digit2', true, 4, 5)).toEqual({ t: 'speed', level: 2 });
    expect(keyAction('Numpad5', true, 4, 5)).toEqual({ t: 'speed', level: 5 });
    expect(keyAction('Digit6', true, 4, 5)).toBeNull();
    expect(keyAction('KeyF', true, 4, 5)).toEqual({ t: 'fullscreen' });
    expect(keyAction('KeyM', true, 4, 5)).toEqual({ t: 'map' });
    expect(keyAction('KeyZ', true, 4, 5)).toBeNull();
  });
});
