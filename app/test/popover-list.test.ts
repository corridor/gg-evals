import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { Popover, type TriggerProps } from '../src/renderer/Popover';
import { activeIndex, matches, moveActive, placePopover } from '../src/renderer/popover-list';

describe('Popover', () => {
  it('closes with Escape from its button too, which can have the focus', () => {
    const pressed = (key: string, open: boolean) => {
      const change = vi.fn();
      let props: TriggerProps | null = null;
      const trigger = (given: TriggerProps) => {
        props = given;
        return null;
      };
      try {
        renderToStaticMarkup(
          createElement(Popover, { open, onOpenChange: change, trigger } as never),
        );
      } catch {
        // An open panel needs a page, which there is none of here. Its button comes first.
      }
      const down = (props as TriggerProps | null)?.onKeyDown;
      down?.({ key, stopPropagation: () => {} } as Parameters<TriggerProps['onKeyDown']>[0]);
      return change.mock.calls;
    };
    expect(pressed('Escape', true)).toEqual([[false]]);
    expect(pressed('Escape', false)).toEqual([]);
    expect(pressed('Enter', true)).toEqual([]);
  });
});

describe('moveActive', () => {
  it('moves through the rows and round the ends', () => {
    expect(moveActive('ArrowDown', 0, 3)).toBe(1);
    expect(moveActive('ArrowDown', 2, 3)).toBe(0);
    expect(moveActive('ArrowUp', 0, 3)).toBe(2);
    expect(moveActive('Home', 2, 3)).toBe(0);
    expect(moveActive('End', 0, 3)).toBe(2);
  });

  it('starts at the first or last row when none is active', () => {
    expect(moveActive('ArrowDown', -1, 3)).toBe(0);
    expect(moveActive('ArrowUp', -1, 3)).toBe(2);
  });

  it('leaves other keys, and an empty list, alone', () => {
    expect(moveActive('a', 0, 3)).toBeNull();
    expect(moveActive('Enter', 0, 3)).toBeNull();
    expect(moveActive('ArrowDown', 0, 0)).toBeNull();
  });
});

describe('matches', () => {
  it('wants every word, in any order and any case', () => {
    expect(matches('τ²-bench retail, customer service', 'Service retail')).toBe(true);
    expect(matches('τ²-bench retail', 'retail bank')).toBe(false);
    expect(matches('anything', '  ')).toBe(true);
  });
});

describe('placePopover', () => {
  const window = { width: 900, height: 600 };
  const button = (left: number, top: number) => ({
    left,
    top,
    right: left + 100,
    bottom: top + 36,
  });

  it('opens under its button when it fits', () => {
    const place = placePopover(button(40, 100), { width: 340, height: 300 }, window);
    expect(place).toMatchObject({ side: 'below', left: 40, offset: 142 });
  });

  it('opens above a button near the bottom', () => {
    const place = placePopover(button(40, 540), { width: 340, height: 300 }, window);
    expect(place).toMatchObject({ side: 'above', offset: 66 });
    expect(place.maxHeight).toBeGreaterThanOrEqual(300);
  });

  it('is no taller than the room on the side with more of it', () => {
    const place = placePopover(button(40, 250), { width: 340, height: 900 }, window);
    expect(place.side).toBe('below');
    expect(place.maxHeight).toBe(600 - 286 - 16);
  });

  it('stays inside the sides of the window', () => {
    expect(placePopover(button(800, 100), { width: 340, height: 10 }, window).left).toBe(550);
    expect(placePopover(button(-20, 100), { width: 340, height: 10 }, window).left).toBe(10);
  });
});

describe('activeIndex', () => {
  it('keeps the same row active when a row is put before it', () => {
    expect(activeIndex(['older', 'oldest'], 'older')).toBe(0);
    expect(activeIndex(['newbie', 'older', 'oldest'], 'older')).toBe(1);
    expect(activeIndex(['newbie'], 'gone')).toBe(0);
    expect(activeIndex(['a', 'b'], null)).toBe(0);
  });
});
