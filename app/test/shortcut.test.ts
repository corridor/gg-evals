import { describe, expect, it } from 'vitest';
import { startsRun } from '../src/renderer/shortcut';

const key = (over: Partial<Parameters<typeof startsRun>[0]> = {}) => ({
  key: 'Enter',
  metaKey: true,
  ctrlKey: false,
  repeat: false,
  defaultPrevented: false,
  target: null,
  ...over,
});

// A stand-in for an element, inside a popover or not.
const element = (inPopover: boolean) =>
  ({
    closest: (s: string) => (s === '[popover]' && inPopover ? {} : null),
  }) as unknown as EventTarget;

describe('the start shortcut', () => {
  it('starts on Cmd or Ctrl and Enter', () => {
    expect(startsRun(key())).toBe(true);
    expect(startsRun(key({ metaKey: false, ctrlKey: true }))).toBe(true);
    expect(startsRun(key({ target: element(false) }))).toBe(true);
    expect(startsRun(key({ metaKey: false }))).toBe(false);
    expect(startsRun(key({ repeat: true }))).toBe(false);
  });

  it('leaves the key to a list that took it, such as a picker choosing its row', () => {
    expect(startsRun(key({ defaultPrevented: true }))).toBe(false);
  });

  it('does nothing from inside a popover, such as a custom task count being typed', () => {
    expect(startsRun(key({ target: element(true) }))).toBe(false);
  });
});
