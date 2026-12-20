import { describe, expect, it } from 'vitest';
import { finished, NOT_SAVING, started, toSend } from '../src/renderer/saving';

describe('saving agents', () => {
  it('sends a name once while it is being saved, and keeps the others saving', () => {
    let s = started(NOT_SAVING, toSend(['A'], NOT_SAVING, []));
    s = started(s, toSend(['B'], s, []));
    expect(toSend(['A'], s, [])).toEqual([]);
    s = finished(s, ['A'], true);
    expect(s.pending).toEqual(['B']);
  });

  it("doesn't send one saved here again before the next find lists it", () => {
    const s = finished(started(NOT_SAVING, ['A']), ['A'], true);
    expect(toSend(['A', 'C'], s, [])).toEqual(['C']);
    expect(toSend(['C'], NOT_SAVING, ['C'])).toEqual([]);
  });

  it('lets a failed save be tried again', () => {
    const s = finished(started(NOT_SAVING, ['A']), ['A'], false);
    expect(toSend(['A'], s, [])).toEqual(['A']);
  });
});
