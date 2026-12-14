import { useEffect, useRef } from 'react';

/**
 * "Are you sure you want to exit?" in the middle of the window, YES or NO. NO has the focus, so that Enter or
 * Space keeps the window open; Esc and a click beside the box are NO as well. Keys are not taken from the
 * page: a drive key let go while the question is open still reaches the drive.
 */
export function ExitDialog({ refused, onYes, onNo }: { refused: boolean; onYes: () => void; onNo: () => void }) {
  const no = useRef<HTMLButtonElement>(null);
  const latest = useRef(onNo);
  latest.current = onNo;
  useEffect(() => {
    no.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.code === 'Escape') latest.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  return (
    <div className="dialog-back" onClick={onNo}>
      <div className="dialog" role="alertdialog" aria-modal="true" aria-labelledby="exit-question" aria-describedby="exit-note" onClick={(event) => event.stopPropagation()}>
        <div className="dialog-title">EXIT</div>
        <div className="dialog-question" id="exit-question">
          Are you sure you want to exit?
        </div>
        <div className="dialog-note" id="exit-note">
          This closes this window only. The rover&apos;s programs keep running: Ctrl-C in the launch&apos;s terminal stops them.
        </div>
        {refused && <div className="dialog-note tone-warn">The browser did not let the page close this window: Ctrl+W closes a tab, Alt+F4 a window.</div>}
        <div className="dialog-keys">
          <button type="button" className="dialog-yes" onClick={onYes}>
            YES
          </button>
          <button type="button" ref={no} onClick={onNo}>
            NO
          </button>
        </div>
      </div>
    </div>
  );
}
