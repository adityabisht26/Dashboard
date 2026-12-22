import { useEffect, useMemo, useState } from 'react';
import { fixed, kbit } from './format';
import { useHello, useStatus } from './hooks';
import { link } from './link/connection';
import { useCell, useNow, useStored } from './link/store';
import { PAGES, pageNamed, type Page } from './pages';
import { Abex } from './panels/Abex';
import { Arm } from './panels/Arm';
import { Camera } from './panels/Camera';
import { Controls } from './panels/Controls';
import { Diagnostics } from './panels/Diagnostics';
import { Mapping } from './panels/Mapping';
import { Overview } from './panels/Overview';
import { Rado } from './panels/Rado';
import { Traversal } from './panels/Traversal';
import { toggleFullscreen } from './useDrive';
import { Badge } from './widgets/basics';
import { ExitDialog } from './widgets/ExitDialog';
import { closeWindow, openPageWindow, ownWindow, plainClick, sectionOnly, sectionUrl, useFullScreen } from './windows';

// there the digits are speed levels (of the drive as in rover_control's dashboard, of the robot arm on ARM)
const DRIVING: Page[] = ['TRAVERSAL', 'ABEX', 'ARM'];

/** "Open in a new window": a box with an arrow out of it, drawn here (no font has a sign for it everywhere). */
function WindowSign() {
  return (
    <svg className="window-sign" viewBox="0 0 12 12" aria-hidden="true">
      <path d="M5 2.5H1.5v8h8V7M7 1.5h3.5V5M10.5 1.5 5.5 6.5" />
    </svg>
  );
}

/** The page named in the address (#traversal), so that a launch file or another window opens on it. */
function pageInAddress(): Page | undefined {
  return pageNamed(window.location.hash);
}

export function App() {
  const now = useNow(250);
  const hello = useHello();
  const state = useCell(link.state);
  const status = useStatus(now);
  const full = useFullScreen();
  const own = useMemo(() => ownWindow(), []);
  const section = useMemo(() => sectionOnly(), []); // a section alone: no tabs, the page of the address only
  const [exitAsked, setExitAsked] = useState(false); // EXIT was pressed: the question is open
  const [exitRefused, setExitRefused] = useState(false);
  const onExit = () => {
    if (!closeWindow()) setExitRefused(true);
  };
  const [stored, setStoredPage] = useStored<Page>('dashboard.page', 'OVERVIEW');
  const [sectionPage, setSectionPage] = useState<Page>(() => pageInAddress() ?? 'OVERVIEW');
  const page = section ? sectionPage : pageNamed(stored) ?? 'OVERVIEW';
  const setPage = section ? setSectionPage : setStoredPage; // a section window does not change the main window's page

  useEffect(() => {
    const fromAddress = () => {
      const named = pageInAddress();
      if (named) setPage(named);
    };
    fromAddress();
    window.addEventListener('hashchange', fromAddress);
    return () => window.removeEventListener('hashchange', fromAddress);
  }, []); // once: the address when the page is opened, then its changes
  useEffect(() => {
    if (pageInAddress() !== page) window.history.replaceState(null, '', '#' + page.toLowerCase());
  }, [page]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ['INPUT', 'SELECT', 'TEXTAREA'].includes(target.tagName)) return;
      if (section || exitAsked || DRIVING.includes(page) || event.ctrlKey || event.altKey || event.metaKey) return;
      const index = Number(event.key) - 1;
      if (Number.isInteger(index) && index >= 0 && index < PAGES.length) setPage(PAGES[index]);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });
  useEffect(() => {
    document.title = section ? `${page} · ${hello?.title ?? 'Rover'}` : `${hello?.title ?? 'Rover'} dashboard`;
  }, [hello?.title, page, section]);

  const open = state.phase === 'open';
  const rover = status?.link.rover;
  return (
    <div className="app">
      <header className="top">
        <span className="title">{hello?.title ?? 'ROVER'}</span>
        {section && <span className="section-name">{page}</span>}
        {open && rover ? (
          <Badge state={rover.connected ? 'connected' : 'disconnected'}>{rover.connected ? 'ROVER LINKED' : 'NO ROVER LINK'}</Badge>
        ) : (
          <Badge state={open ? 'warning' : state.phase === 'connecting' ? 'warning' : 'disconnected'}>
            {open ? 'NO STATUS' : state.phase === 'connecting' ? 'CONNECTING' : 'BASE STATION PROGRAM NOT RUNNING'}
          </Badge>
        )}
        {!open && state.phase === 'lost' && <span className="top-item tone-bad">this page lost the base station program {fixed((now - state.since) / 1000, 0)} s ago · trying again</span>}
        <span className="top-item">
          MODE <b className={status?.mode === 'AUTONOMOUS' ? 'tone-warn' : ''}>{status?.mode ?? '—'}</b>
        </span>
        {!section && (
          <>
            <span className="top-item" title="A ping from the base station to the rover and back, over the radio">
              ROUND TRIP <b className={rover?.rtt_ms != null && rover.rtt_ms > 500 ? 'tone-warn' : ''}>{rover?.rtt_ms == null ? '—' : fixed(rover.rtt_ms, 0) + ' ms'}</b>
            </span>
            <span className="top-item" title="Telemetry arriving from the rover (the video comes beside it, see DIAGNOSTICS)">
              TELEMETRY <b>{rover?.connected ? kbit(rover.bps) : '—'}</b>
            </span>
          </>
        )}
        <span className="top-end">
          {full === 'browser' ? (
            <span className="top-item" title="This window is full screen as a browser window: F11 leaves it">
              F11 LEAVES FULL SCREEN
            </span>
          ) : (
            <button type="button" onClick={() => toggleFullscreen(document.documentElement)} title="The dashboard on the whole screen; F11 does the same">
              {full === 'page' ? 'LEAVE FULL SCREEN' : 'FULL SCREEN'}
            </button>
          )}
          {own && (
            <button
              type="button"
              className={exitAsked ? 'button-ask' : ''}
              onClick={() => {
                setExitRefused(false);
                setExitAsked(true);
              }}
              title="Close this window (asks first). The rover's programs keep running; Ctrl-C in the launch's terminal stops them and closes this window too"
            >
              EXIT
            </button>
          )}
        </span>
      </header>
      {open && rover && !rover.connected && (
        <div className="banner banner-bad" role="alert">
          NO LINK TO THE ROVER ({rover.address}) · {rover.text}
        </div>
      )}
      {status?.health?.unheard && (
        <div className="banner banner-bad" role="alert">
          THE DASHBOARD RECEIVES NOTHING FROM THE ROVER'S NODES · {status.health.unheard}
        </div>
      )}
      {status?.read_only && (
        <div className="banner" role="status">
          READ-ONLY · AUTONOMOUS MODE · the rover acts on nothing this dashboard sends · view switches still work
        </div>
      )}
      {!section && (
      <nav className="tabs">
        {PAGES.map((name, i) => (
          <span className={name === page ? 'tab-pair tab-pair-on' : 'tab-pair'} key={name}>
            <a
              className={name === page ? 'tab tab-on' : 'tab'}
              href={sectionUrl(name)}
              title={`${name} (key ${i + 1}) · Ctrl-click or the right button: this section alone in a new tab or window`}
              onClick={(event) => {
                if (!plainClick(event)) return; // the browser opens the link elsewhere
                event.preventDefault();
                setPage(name);
              }}
            >
              <span className="key">{i + 1}</span> {name}
            </a>
            <button type="button" className="tab-window" title={`${name} alone in a new window`} aria-label={`${name} alone in a new window`} onClick={() => openPageWindow(name)}>
              <WindowSign />
            </button>
          </span>
        ))}
      </nav>
      )}
      <main className={page === 'TRAVERSAL' ? 'page page-full' : 'page'}>
        {page === 'OVERVIEW' && <Overview status={status} now={now} />}
        {page === 'CAMERA' && <Camera status={status} now={now} />}
        {page === 'MAPPING' && <Mapping status={status} now={now} />}
        {page === 'DIAGNOSTICS' && <Diagnostics status={status} now={now} />}
        {page === 'CONTROLS' && <Controls status={status} />}
        {page === 'RADO' && <Rado status={status} now={now} />}
        {page === 'TRAVERSAL' && <Traversal status={status} now={now} />}
        {page === 'ABEX' && <Abex status={status} now={now} />}
        {page === 'ARM' && <Arm status={status} now={now} />}
      </main>
      {exitAsked && <ExitDialog refused={exitRefused} onYes={onExit} onNo={() => setExitAsked(false)} />}
    </div>
  );
}
