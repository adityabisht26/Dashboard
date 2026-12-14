// The dashboard in more than one window, and on the whole screen. Every window is a browser of the dashboard
// of its own: it has its own streams, and what it shows is switched on and off apart from the others.

import { useEffect, useState } from 'react';

interface Where {
  origin: string;
  pathname: string;
  search: string;
}

/** The address of a page of the dashboard: this address with the page after the #. */
export function pageUrl(page: string, where: Where = window.location): string {
  return `${where.origin}${where.pathname}${where.search}#${page.toLowerCase()}`;
}

/** A click the page takes itself: the main button, no key held. With Ctrl, Shift or the middle button the
 *  browser opens the tab's link in a new tab or window, as it does with any link. */
export function plainClick(event: { button: number; ctrlKey: boolean; shiftKey: boolean; altKey: boolean; metaKey: boolean }): boolean {
  return event.button === 0 && !event.ctrlKey && !event.shiftKey && !event.altKey && !event.metaKey;
}

/** The address of one section (page) alone (?view=section): that section with a slim bar, no tabs. A tab's
 *  link points there, so that a section opened in a new tab or window is that section only. */
export function sectionUrl(page: string, where: Where = window.location): string {
  const query = new URLSearchParams(where.search);
  query.delete('window');
  query.set('view', 'section');
  return `${where.origin}${where.pathname}?${query.toString()}#${page.toLowerCase()}`;
}

/** The address of a section for a window opened from this one: the section alone, marked ?window=popup. */
export function popupUrl(page: string, where: Where = window.location): string {
  const query = new URLSearchParams(where.search);
  query.set('window', 'popup');
  query.set('view', 'section');
  return `${where.origin}${where.pathname}?${query.toString()}#${page.toLowerCase()}`;
}

/** Whether this window shows one section alone (opened from a tab of the dashboard). */
export function sectionOnly(search: string = window.location.search): boolean {
  return new URLSearchParams(search).get('view') === 'section';
}

/** A section in a window of its own, as large as the screen, without the other sections. One window per
 *  section: asked again, the same window comes to the front. */
export function openPageWindow(page: string): void {
  const width = window.screen.availWidth || 1600;
  const height = window.screen.availHeight || 1000;
  const opened = window.open(popupUrl(page), `rover_${page.toLowerCase()}`, `popup=yes,left=0,top=0,width=${width},height=${height}`);
  opened?.focus();
}

/** Whether the page is in a window of its own: the one a launch file opened (?window=app), one opened from
 *  the page (?window=popup), or a section opened alone (?view=section). Such a window offers EXIT; the
 *  dashboard in an ordinary tab of a browser does not (the browser closes it). */
export function ownWindow(search: string = window.location.search): boolean {
  const query = new URLSearchParams(search);
  return query.has('window') || query.get('view') === 'section';
}

/** Closes this window. False when the browser does not let the page close it: it lets a page close a window
 *  that a page opened, or one that has shown nothing else (the launch files' window). */
export function closeWindow(): boolean {
  window.close();
  return window.closed;
}

/** 'page': the page asked for the whole screen (FULL SCREEN, F on TRAVERSAL); 'browser': the browser window
 *  is full screen itself (F11, or the window the launch files open), which only F11 leaves; 'off'. */
export type FullScreen = 'page' | 'browser' | 'off';

export function fullScreen(): FullScreen {
  if (document.fullscreenElement) return 'page';
  return window.matchMedia?.('(display-mode: fullscreen)').matches ? 'browser' : 'off';
}

export function useFullScreen(): FullScreen {
  const [state, setState] = useState<FullScreen>(fullScreen);
  useEffect(() => {
    const update = () => setState(fullScreen());
    document.addEventListener('fullscreenchange', update);
    window.addEventListener('resize', update);
    return () => {
      document.removeEventListener('fullscreenchange', update);
      window.removeEventListener('resize', update);
    };
  }, []);
  return state;
}
