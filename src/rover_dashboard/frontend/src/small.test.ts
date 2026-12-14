import { describe, expect, it } from 'vitest';
import { age, clock, DASH, degrees, described, fixed, kbit, megabytes } from './format';
import { costColour } from './terrain';
import { elapsed, fresh, parse, remaining, reset, start, stop } from './timers';

describe('numbers as they are shown', () => {
  it('shows a dash for what is not there', () => {
    expect(fixed(null)).toBe(DASH);
    expect(fixed(undefined)).toBe(DASH);
    expect(fixed(NaN)).toBe(DASH);
    expect(kbit(null)).toBe(DASH);
    expect(age(null)).toBe(DASH);
    expect(degrees(null)).toBe(DASH);
    expect(megabytes(undefined)).toBe(DASH);
  });

  it('formats values', () => {
    expect(fixed(2.846, 2, ' m')).toBe('2.85 m');
    expect(kbit(812000)).toBe('812 kbit/s');
    expect(kbit(2000000)).toBe('2.00 Mbit/s');
    expect(age(0.44)).toBe('0.4 s');
    expect(age(75)).toBe('75 s');
    expect(age(600)).toBe('10 min');
    expect(degrees(12.9715987)).toBe('12.971599');
    expect(megabytes(512)).toBe('512 MB');
    expect(megabytes(15872)).toBe('15.5 GB');
    expect(clock(600)).toBe('10:00');
    expect(clock(59.9)).toBe('0:59');
    expect(clock(-5)).toBe('-0:05');
  });
});

describe('requests in a few words', () => {
  it('names what was asked', () => {
    expect(described({ t: 'setting', name: 'jpeg.quality', value: 30 })).toBe('jpeg.quality = 30');
    expect(described({ t: 'parameter', name: 'detector.confidence', value: 0.5 })).toBe('detector.confidence = 0.5');
    expect(described({ t: 'mode', mode: 'AUTONOMOUS' })).toBe('mode AUTONOMOUS');
    expect(described({ t: 'streams', set: { rgb: true, depth: false } })).toBe('rgb on, depth off');
    expect(described({ t: 'streams', set: { a: false, b: false, c: false, d: true } })).toBe('1 streams on, 3 off');
    expect(described({ t: 'cloud' })).toBe('point cloud');
  });
});

describe('the mission timers', () => {
  it('count down while running and keep their time while stopped', () => {
    let timer = fresh(600);
    expect(remaining(timer, 1000)).toBe(600);
    timer = start(timer, 1000);
    expect(remaining(timer, 61000)).toBe(540);
    timer = stop(timer, 61000);
    expect(remaining(timer, 500000)).toBe(540);
    timer = start(timer, 500000);
    expect(elapsed(timer, 530000)).toBe(90);
    expect(start(timer, 999999)).toBe(timer); // starting twice changes nothing
    expect(remaining(timer, 500000 + 600000)).toBe(-60); // past the limit: negative
    expect(remaining(reset(timer), 0)).toBe(600);
  });

  it('survive a reload and ignore what is not theirs', () => {
    const timer = start(fresh(900), 5000);
    expect(parse(JSON.stringify(timer), 900)).toEqual(timer);
    expect(parse(null, 900)).toEqual(fresh(900));
    expect(parse('{"startedAt":"yesterday"}', 900)).toEqual(fresh(900));
    expect(parse('not json', 600)).toEqual(fresh(600));
  });
});

describe('terrain colours', () => {
  it('shows unknown as clear and lethal as red', () => {
    expect(costColour(255, 255)[3]).toBe(0);
    expect(costColour(100, 255)).toEqual([255, 98, 98, 215]);
    expect(costColour(0, 255)[3]).toBeGreaterThan(0);
    expect(costColour(99, 255)[0]).toBeGreaterThan(costColour(0, 255)[0]);
  });
});
