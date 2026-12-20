type Key = Pick<KeyboardEvent, 'key' | 'metaKey' | 'ctrlKey' | 'repeat' | 'defaultPrevented'> & {
  target: EventTarget | null;
};

const inPopover = (target: EventTarget | null): boolean => {
  const el = target as Element | null;
  return typeof el?.closest === 'function' && el.closest('[popover]') !== null;
};

/**
 * Whether a key press anywhere in the window starts the run: Cmd or Ctrl and Enter. Not when a list took the key to
 * choose a row, and not from inside a popover, where what is typed isn't chosen yet.
 */
export function startsRun(e: Key): boolean {
  return (
    e.key === 'Enter' &&
    (e.metaKey || e.ctrlKey) &&
    !e.repeat &&
    !e.defaultPrevented &&
    !inPopover(e.target)
  );
}
