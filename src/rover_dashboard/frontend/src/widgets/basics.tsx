import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { State } from '../link/types';

export function Badge({ state, children }: { state: State | 'info'; children: ReactNode }) {
  return <span className={`badge badge-${state}`}>{children}</span>;
}

export function Panel({ title, right, children, className = '' }: { title: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`panel ${className}`}>
      <header className="panel-head">
        <span className="panel-title">{title}</span>
        <span className="panel-right">{right}</span>
      </header>
      <div className="panel-body">{children}</div>
    </section>
  );
}

export function Readout({ label, value, tone = '' }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div className="readout">
      <span className="readout-label">{label}</span>
      <span className={`readout-value ${tone}`}>{value}</span>
    </div>
  );
}

export function Toggle({ label, on, onChange, disabled = false, hint = '' }: { label: string; on: boolean; onChange: (on: boolean) => void; disabled?: boolean; hint?: string }) {
  return (
    <button type="button" className={`toggle ${on ? 'toggle-on' : ''}`} disabled={disabled} title={hint} aria-pressed={on} onClick={() => onChange(!on)}>
      <span className="toggle-mark">{on ? '■' : '□'}</span> {label}
    </button>
  );
}

export function Choice<T extends string | number>({ options, value, onChange, unit = '', disabled = false, hint = '' }: { options: T[]; value: T; onChange: (value: T) => void; unit?: string; disabled?: boolean; hint?: string }) {
  return (
    <span className="choice" title={hint}>
      {options.map((option) => (
        <button type="button" key={String(option)} className={option === value ? 'choice-on' : ''} disabled={disabled} aria-pressed={option === value} onClick={() => onChange(option)}>
          {option}
          {unit}
        </button>
      ))}
    </span>
  );
}

export type Draw = (context: CanvasRenderingContext2D, width: number, height: number) => void;

/** A canvas that fills its box, sharp on any screen. `draw` is called on every render, in CSS pixels.
 *  onDrag: the pointer dragged by (dx, dy) pixels; onWheel: the wheel turned (deltaY > 0 = towards the user)
 *  with the pointer at (x, y) of the canvas; onReset: a double click. */
export function Canvas({
  draw,
  onDrag,
  onWheel,
  onReset,
}: {
  draw: Draw;
  onDrag?: (dx: number, dy: number) => void;
  onWheel?: (deltaY: number, x: number, y: number) => void;
  onReset?: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState<[number, number]>([0, 0]);
  const wheel = useRef(onWheel);
  wheel.current = onWheel;

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    // not React's onWheel: that listener is passive and could not keep the page from scrolling
    const turned = (event: WheelEvent) => {
      if (!wheel.current) return;
      event.preventDefault();
      const at = element.getBoundingClientRect();
      wheel.current(event.deltaY, event.clientX - at.left, event.clientY - at.top);
    };
    element.addEventListener('wheel', turned, { passive: false });
    return () => element.removeEventListener('wheel', turned);
  }, []);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => setSize([element.clientWidth, element.clientHeight]);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const element = canvas.current;
    if (!element || !size[0] || !size[1]) return;
    const ratio = window.devicePixelRatio || 1;
    const width = Math.round(size[0] * ratio);
    const height = Math.round(size[1] * ratio);
    if (element.width !== width || element.height !== height) {
      element.width = width;
      element.height = height;
    }
    const context = element.getContext('2d');
    if (!context) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, size[0], size[1]);
    draw(context, size[0], size[1]);
  });

  const drag = useRef<[number, number] | null>(null);
  return (
    <div className="canvas-box" ref={box}>
      <canvas
        ref={canvas}
        style={{ width: size[0], height: size[1], cursor: onDrag ? 'grab' : 'default' }}
        onPointerDown={(event) => {
          if (!onDrag) return;
          drag.current = [event.clientX, event.clientY];
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          if (!onDrag || !drag.current) return;
          onDrag(event.clientX - drag.current[0], event.clientY - drag.current[1]);
          drag.current = [event.clientX, event.clientY];
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        onDoubleClick={() => onReset?.()}
      />
    </div>
  );
}

/** A button that acts while it is held: `onHold(true)` when it is pressed, `onHold(false)` when it is let go,
 *  the pointer leaves it or the press is taken away (another window, a touch cancelled). */
export function HoldButton({ label, onHold, disabled = false, held = false, hint = '' }: { label: ReactNode; onHold: (down: boolean) => void; disabled?: boolean; held?: boolean; hint?: string }) {
  const down = useRef(false);
  const set = (value: boolean) => {
    if (down.current === value) return;
    down.current = value;
    onHold(value);
  };
  useEffect(() => () => set(false), []); // the page is left with the button down
  return (
    <button
      type="button"
      className={`hold ${held ? 'hold-on' : ''}`}
      disabled={disabled}
      title={hint}
      onPointerDown={(event) => {
        if (disabled || event.button !== 0) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        set(true);
      }}
      onPointerUp={() => set(false)}
      onPointerCancel={() => set(false)}
      onLostPointerCapture={() => set(false)}
      onContextMenu={(event) => event.preventDefault()}
    >
      {label}
    </button>
  );
}
