import fs from 'node:fs';
import path from 'node:path';
import { THEMES, type ThemeName } from '../shared/window';

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** What is kept between launches: where the window was, and the theme, so it opens in the right colour. */
export interface Saved {
  bounds: Rect | null;
  maximized: boolean;
  theme: ThemeName;
}

export const SIZE = { width: 1100, height: 760, minWidth: 900, minHeight: 600 };

// Less of the window than this on a screen and it is put back in the middle of the main one.
const VISIBLE = 120;

const isRect = (v: unknown): v is Rect =>
  typeof v === 'object' &&
  v !== null &&
  ['x', 'y', 'width', 'height'].every((k) => Number.isFinite((v as Record<string, unknown>)[k]));

export function readSaved(file: string): Saved {
  try {
    const raw = JSON.parse(fs.readFileSync(file, 'utf8')) as Record<string, unknown>;
    return {
      bounds: isRect(raw.bounds) ? raw.bounds : null,
      maximized: raw.maximized === true,
      theme: (THEMES as readonly unknown[]).includes(raw.theme)
        ? (raw.theme as ThemeName)
        : 'system',
    };
  } catch {
    return { bounds: null, maximized: false, theme: 'system' };
  }
}

export function writeSaved(file: string, saved: Saved): void {
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(saved, null, 2));
  } catch {
    // Opening at the usual size next time is no reason to stop.
  }
}

function overlapSize(a: Rect, b: Rect): { width: number; height: number } {
  return {
    width: Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x),
    height: Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y),
  };
}

function overlap(a: Rect, b: Rect): number {
  const { width, height } = overlapSize(a, b);
  return width > 0 && height > 0 ? width * height : 0;
}

/**
 * Where the window opens: where it was, moved and shrunk to fit the screen it is mostly on. When too little of it
 * would be on any screen (one that was unplugged, say), at its size in the middle of the main screen: no x and y.
 * `screens` are work areas, the main one first.
 */
export function placeWindow(
  saved: Rect | null,
  screens: Rect[],
): Partial<Rect> & {
  width: number;
  height: number;
} {
  const main = screens[0];
  const sized = (r: { width: number; height: number }, area: Rect | undefined) => ({
    width: Math.max(SIZE.minWidth, Math.min(Math.round(r.width), area?.width ?? r.width)),
    height: Math.max(SIZE.minHeight, Math.min(Math.round(r.height), area?.height ?? r.height)),
  });
  if (saved === null) return sized(SIZE, main);

  let best: Rect | undefined;
  let most = 0;
  for (const area of screens) {
    const o = overlap(saved, area);
    if (o > most) {
      most = o;
      best = area;
    }
  }
  const seen = best ? overlapSize(saved, best) : { width: 0, height: 0 };
  if (!best || seen.width < VISIBLE || seen.height < VISIBLE) return sized(saved, main);

  const size = sized(saved, best);
  // Inside the screen where it fits. Where it can't (a screen smaller than the smallest window), the top-left corner
  // stays on it, so the title bar can still be reached, and the rest runs off the right and bottom.
  const inside = (at: number, start: number, room: number, size: number) =>
    Math.max(start, Math.min(Math.round(at), start + room - size));
  const x = inside(saved.x, best.x, best.width, size.width);
  const y = inside(saved.y, best.y, best.height, size.height);
  return { x, y, ...size };
}
