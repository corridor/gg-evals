import { useEffect, useRef } from 'react';
import { startsRun } from './shortcut';

/** What the menu bar hears: the way to start while the card's Start is enabled, else null. */
export const menuStart = (canStart: boolean, start: () => void): (() => void) | null =>
  canStart ? start : null;

/** Starts the run from the keyboard and from the menu bar too, exactly while the screen's Start is enabled. */
export function useStart(
  canStart: boolean,
  start: () => void,
  onCanStart?: (start: (() => void) | null) => void,
) {
  const latest = useRef(start);
  latest.current = start;
  const can = useRef(canStart);
  can.current = canStart;
  useEffect(() => {
    onCanStart?.(menuStart(canStart, () => latest.current()));
  }, [canStart, onCanStart]);
  useEffect(
    () => () => {
      onCanStart?.(null);
    },
    [onCanStart],
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (startsRun(e)) {
        e.preventDefault();
        if (can.current) latest.current();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, []);
}
