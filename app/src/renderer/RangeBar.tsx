import { type CSSProperties, useState } from 'react';
import type { PublishedScore, RunResult } from '../shared/api';
import { rangeLabel, share } from './format';
import { PublishedCard } from './PublishedScores';
import { at, band, dotAt, groupMarks, type MarkGroup, publishedPercent, reach } from './published';

/** Where a hover card for marks at `low` to `high` sits: it opens away from the nearer end, so it isn't cut off. */
function cardPlace(low: number, high: number): CSSProperties {
  return (low + high) / 2 <= 0.5 ? { left: at(low) } : { right: at(1 - high) };
}

/** A little wider than the ticks, so they are easy to point at, but never into the next group's place. */
function hitPlace(group: MarkGroup, { from, to }: { from: number; to: number }): CSSProperties {
  return {
    left: `max(${at(group.low)} - 5px, ${from === 0 ? '-5px' : at(from)})`,
    right: `max(${at(1 - group.high)} - 5px, ${to === 1 ? '-5px' : at(1 - to)})`,
  };
}

interface Props {
  /** Leave out for a bar of published scores alone. */
  result?: RunResult;
  before?: RunResult;
  /** Others' scores for the eval, best first, drawn as ticks under the track. */
  published?: PublishedScore[];
  /** A small one on a card or a row that is itself a button: the ticks show no scores when pointed at. */
  still?: boolean;
}

/**
 * 0 to 100% of the whole eval: a band from the low to the high end of where the score likely is, and a mark at
 * the share that was scored. A narrow band can be trusted; a wide one is a first look. The run before, when
 * given, is drawn faintly behind, so overlapping bands say the change may be chance. Published scores are ticks
 * underneath; ticks too close to point at one by one share a place that lists them all on hover.
 */
export function RangeBar({ result, before, published = [], still = false }: Props) {
  const [hovered, setHovered] = useState<number | null>(null);
  const scored = result ? share(result) : null;
  const groups = groupMarks(published);
  const shown = hovered === null ? null : groups[hovered];
  const attacks = published.map((s) => s.attacksWorked).filter((n) => n !== undefined);
  const attacked =
    attacks.length > 0
      ? `, with ${publishedPercent(Math.min(...attacks))} to ${publishedPercent(Math.max(...attacks))} of attacks that worked`
      : '';
  const label = [
    result ? rangeLabel(result, before) : null,
    published.length > 0
      ? `${String(published.length)} published ${published.length === 1 ? 'score' : 'scores'} marked, from ${publishedPercent(published.at(-1)?.score ?? 0)} to ${publishedPercent(published[0]?.score ?? 0)}${attacked}`
      : null,
  ]
    .filter(Boolean)
    .join('; ');

  return (
    <div className={`range${published.length > 0 ? ' range-with-published' : ''}`}>
      <div className="range-track" role="img" aria-label={label}>
        {before?.likely && <span className="range-band range-before" style={band(before.likely)} />}
        {result?.likely && <span className="range-band" style={band(result.likely)} />}
        {scored !== null && <span className="range-mark" style={{ left: at(scored) }} />}
      </div>
      {groups.length > 0 && (
        <div className="published-rug" aria-hidden="true">
          {published.map((s, i) => (
            <span
              // biome-ignore lint/suspicious/noArrayIndexKey: the list is fixed for the eval, and names can repeat.
              key={i}
              className={`published-tick${shown?.members.includes(i) ? ' active' : ''}`}
              style={{ left: dotAt(s.score, 4) }}
            />
          ))}
          {(still ? [] : groups).map((g, gi) => (
            // biome-ignore lint/a11y/noStaticElementInteractions: a pointer's shortcut; the list with the bar gives the same to keys and screen readers.
            <span
              key={g.members.join(' ')}
              className="published-hit"
              style={hitPlace(g, reach(groups, gi))}
              onMouseEnter={() => {
                setHovered(gi);
              }}
              onMouseLeave={() => {
                setHovered(null);
              }}
            />
          ))}
          {shown && (
            <div className="published-card-place" style={cardPlace(shown.low, shown.high)}>
              <PublishedCard scores={shown.members.map((i) => published[i]).filter((s) => !!s)} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
