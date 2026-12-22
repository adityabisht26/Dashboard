import { describe, expect, it } from 'vitest';
import { browserPhotoName, cameraWord, fileUrl, utcStamp, whyNoVideo } from './cameras';
import { driver, duration, sizeText, described } from './format';
import { PAGES, pageNamed } from './pages';
import { ownWindow, pageUrl, plainClick, popupUrl, sectionOnly, sectionUrl } from './windows';

const WHERE = { origin: 'http://10.0.0.2:8080', pathname: '/', search: '' };
const CLICK = { button: 0, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false };

describe('pages in windows of their own', () => {
  it('gives each page an address of its own', () => {
    expect(pageUrl('TRAVERSAL', WHERE)).toBe('http://10.0.0.2:8080/#traversal');
    expect(pageUrl('OVERVIEW', { ...WHERE, search: '?x=1' })).toBe('http://10.0.0.2:8080/?x=1#overview');
  });

  it('opens a section alone, in a window of its own or in a tab, which then knows it is one', () => {
    expect(popupUrl('MAPPING', WHERE)).toBe('http://10.0.0.2:8080/?window=popup&view=section#mapping');
    expect(popupUrl('RADO', { ...WHERE, search: '?window=app' })).toBe('http://10.0.0.2:8080/?window=popup&view=section#rado');
    expect(popupUrl('ABEX', { ...WHERE, search: '?x=1' })).toBe('http://10.0.0.2:8080/?x=1&window=popup&view=section#abex');
    expect(sectionUrl('CAMERA', { ...WHERE, search: '?window=app' })).toBe('http://10.0.0.2:8080/?view=section#camera');
    expect(sectionOnly('?view=section')).toBe(true);
    expect(sectionOnly('?window=popup&view=section')).toBe(true);
    expect(sectionOnly('?window=app')).toBe(false); // the launch files' window: the whole dashboard
    expect(sectionOnly('')).toBe(false);
    expect(ownWindow('?window=app')).toBe(true); // the launch files' window
    expect(ownWindow('?window=popup&view=section')).toBe(true);
    expect(ownWindow('?view=section')).toBe(true); // a section opened in a new tab offers EXIT as well
    expect(ownWindow('')).toBe(false); // the dashboard in a tab of a browser: the browser closes it
    expect(ownWindow('?x=1')).toBe(false);
  });

  it('has nine sections, and opens the one that took the place of a former one', () => {
    expect(PAGES).toEqual(['OVERVIEW', 'TRAVERSAL', 'CAMERA', 'MAPPING', 'DIAGNOSTICS', 'CONTROLS', 'RADO', 'ABEX', 'ARM']);
    expect(pageNamed('#mapping')).toBe('MAPPING');
    expect(pageNamed('rado')).toBe('RADO');
    expect(pageNamed('#recon')).toBe('RADO'); // renamed on 2026-12-10
    expect(pageNamed('FUSION')).toBe('MAPPING');
    expect(pageNamed('#lidar')).toBe('MAPPING'); // the lidar was taken off the rover
    expect(pageNamed('#nothing')).toBeUndefined();
    expect(pageNamed(undefined)).toBeUndefined();
  });

  it('leaves a click with a key held, or of another button, to the browser', () => {
    expect(plainClick(CLICK)).toBe(true);
    expect(plainClick({ ...CLICK, ctrlKey: true })).toBe(false);
    expect(plainClick({ ...CLICK, shiftKey: true })).toBe(false);
    expect(plainClick({ ...CLICK, metaKey: true })).toBe(false);
    expect(plainClick({ ...CLICK, button: 1 })).toBe(false);
  });
});

describe('the mode', () => {
  it('is MANUAL whenever the operators drive', () => {
    expect(driver('TELEOP')).toBe('MANUAL');
    expect(driver('RECON')).toBe('MANUAL');
    expect(driver('AUTONOMOUS')).toBe('AUTONOMOUS');
    expect(driver(undefined)).toBeUndefined();
  });

  it('says how long it has been so', () => {
    expect(duration(0)).toBe('0:00');
    expect(duration(75.6)).toBe('1:15');
    expect(duration(3599)).toBe('59:59');
    expect(duration(3600 + 62)).toBe('1:01:02');
    expect(duration(-3)).toBe('0:00');
    expect(duration(null)).toBe('—');
  });
});

describe('the CAMERA page', () => {
  it('names files as the rover does, in UTC', () => {
    const at = new Date(Date.UTC(2026, 11, 9, 10, 15, 30, 7));
    expect(utcStamp(at)).toBe('20261209_101530_007Z');
    expect(browserPhotoName('cam3', at)).toBe('photo_cam3_20261209_101530_007Z_browser.jpg');
    expect(browserPhotoName('drive_video', at)).toBe('photo_drive_20261209_101530_007Z_browser.jpg');
    expect(cameraWord('d455_video')).toBe('d455');
  });

  it('fetches a file by its name only', () => {
    expect(fileUrl('photo_cam3_20261209_101530_007Z.jpg')).toBe('api/cameras/file?name=photo_cam3_20261209_101530_007Z.jpg');
    expect(fileUrl('../a b&c')).toBe('api/cameras/file?name=..%2Fa%20b%26c');
  });

  it('says why a camera shows no picture, in the words of the end that knows', () => {
    const here = { port: 5600, receiving: true, rx_fps: 0, rx_command: '', rx_text: '' };
    expect(whyNoVideo(undefined)).toBe('no picture yet');
    // the base station knows: no link, or nothing arriving on its UDP port
    expect(whyNoVideo({ ...here, state: 'on', rx_text: 'no video: no link to the rover' })).toBe('no video: no link to the rover');
    // else the rover knows: no camera, the encoder failed, still starting
    expect(whyNoVideo({ ...here, state: 'no camera', text: 'no camera for this tile' })).toBe('NO CAMERA on the rover: no camera for this tile');
    expect(whyNoVideo({ ...here, state: 'failed', text: 'the camera gives no picture' })).toBe('FAILED on the rover: the camera gives no picture');
    expect(whyNoVideo({ ...here, state: 'on' })).toContain('waiting for the first picture');
    expect(whyNoVideo(here)).toBe('no picture: the rover is not heard');
  });

  it('shows sizes and names the requests', () => {
    expect(sizeText(512)).toBe('512 B');
    expect(sizeText(340_400)).toBe('340 kB');
    expect(sizeText(12_340_000)).toBe('12.3 MB');
    expect(sizeText(1_400_000_000)).toBe('1.40 GB');
    expect(sizeText(undefined)).toBe('—');
    expect(described({ t: 'camera', action: 'photo', stream: 'cam3' })).toBe('photo of cam3');
    expect(described({ t: 'camera', action: 'record', stream: 'drive_video', on: true })).toBe('recording of drive_video on');
    expect(described({ t: 'camera', action: 'record', stream: 'drive_video', on: false })).toBe('recording of drive_video off');
  });
});
