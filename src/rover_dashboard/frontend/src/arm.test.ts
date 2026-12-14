import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { armKeyAction, JogReporter, jointOfKey, keyNames, type Held } from './arm';
import { farFirst } from './widgets/CloudView';

describe('the keys of the robot arm', () => {
  it('gives every joint a column of the keyboard: the upper key the + way, the one below the - way', () => {
    expect(jointOfKey('KeyQ', 6)).toEqual([0, 1]);
    expect(jointOfKey('KeyA', 6)).toEqual([0, -1]);
    expect(jointOfKey('KeyY', 6)).toEqual([5, 1]);
    expect(jointOfKey('KeyH', 6)).toEqual([5, -1]);
    expect(keyNames(1)).toEqual(['W', 'S']);
    expect(keyNames(11)).toEqual(['', '']); // more joints than columns: the buttons only
  });

  it('moves no joint the arm does not have', () => {
    expect(jointOfKey('KeyE', 2)).toBeNull();
    expect(jointOfKey('KeyQ', 0)).toBeNull(); // not set up
    expect(jointOfKey('KeyZ', 6)).toBeNull();
  });

  it('enables with Enter, disables with Space, and sets the speed with the digits', () => {
    expect(armKeyAction('Enter', false, 5)).toEqual({ t: 'enable', on: true });
    expect(armKeyAction('Enter', true, 5)).toEqual({ t: 'enable', on: false });
    expect(armKeyAction('Space', false, 5)).toEqual({ t: 'enable', on: false }); // never enables
    expect(armKeyAction('Digit3', true, 5)).toEqual({ t: 'speed', level: 3 });
    expect(armKeyAction('Digit7', true, 5)).toBeNull();
    expect(armKeyAction('KeyM', true, 5)).toBeNull();
  });
});

describe('what is held of the arm', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('is reported at once, then ten times a second, and once more when it is let go', () => {
    const sent: Held[] = [];
    const jog = new JogReporter((held) => sent.push(held), 100);
    jog.set(1, 1, true);
    expect(sent).toEqual([[[1, 1]]]);
    vi.advanceTimersByTime(350);
    expect(sent.length).toBe(4);
    jog.set(1, 1, false);
    expect(sent[sent.length - 1]).toEqual([]);
    vi.advanceTimersByTime(500);
    expect(sent.length).toBe(5); // then nothing: the rover's dead man has nothing to wait for
  });

  it('holds several joints at once, and a joint held both ways stands still', () => {
    const sent: Held[] = [];
    const jog = new JogReporter((held) => sent.push(held), 100);
    jog.set(2, -1, true);
    jog.set(0, 1, true);
    expect(sent[sent.length - 1]).toEqual([[0, 1], [2, -1]]);
    jog.set(2, 1, true); // the key and the button of the other direction
    expect(sent[sent.length - 1]).toEqual([[0, 1]]);
    jog.set(2, -1, false);
    expect(sent[sent.length - 1]).toEqual([[0, 1], [2, 1]]);
  });

  it('ignores the keyboard repeating a key that is down', () => {
    const sent: Held[] = [];
    const jog = new JogReporter((held) => sent.push(held), 100);
    jog.set(0, 1, true);
    jog.set(0, 1, true);
    jog.set(0, 1, true);
    expect(sent.length).toBe(1);
  });

  it('lets everything go when the page loses the keyboard', () => {
    const sent: Held[] = [];
    const jog = new JogReporter((held) => sent.push(held), 100);
    jog.set(0, 1, true);
    jog.set(3, -1, true);
    jog.releaseAll();
    expect(sent[sent.length - 1]).toEqual([]);
    vi.advanceTimersByTime(500);
    expect(sent.length).toBe(3);
    jog.releaseAll(); // nothing was held: nothing is said
    expect(sent.length).toBe(3);
  });
});

describe('the order in which the points of a cloud are drawn', () => {
  it('is farthest first, so that the near ones cover them', () => {
    const order = farFirst(new Float32Array([2, 9, -1, 5]));
    expect([...order]).toEqual([1, 3, 0, 2]);
  });

  it('copes with no points and with points all at one depth', () => {
    expect(farFirst(new Float32Array(0)).length).toBe(0);
    expect([...farFirst(new Float32Array([4, 4, 4]))].sort()).toEqual([0, 1, 2]);
  });
});
