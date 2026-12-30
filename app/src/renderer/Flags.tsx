import type { CSSProperties } from 'react';
import type { PublishedScore } from '../shared/api';
import { dotAt, placeFlags, publishedText } from './published';
import { RangeBar } from './RangeBar';

const ROWS = 4;
/** A letter's width as a part of the line, at the narrowest the line gets. */
const LETTER = 0.0125;

const nameOf = (s: PublishedScore): string => `${s.who} ${publishedText(s)}`;

/** Published scores on the line from 0 to 100%, with a name under each mark there is room for. */
export function Flags({ published }: { published: PublishedScore[] }) {
  const flags = placeFlags(
    published.map((s) => s.score),
    published.map((s) => nameOf(s).length * LETTER),
    ROWS,
  );
  const rows = Math.max(0, ...flags.map((f) => f.row + 1));
  return (
    <div className="flags">
      <RangeBar published={published} />
      <ul style={{ '--rows-down': rows } as CSSProperties}>
        {flags.map(({ index, row, side }) => {
          const s = published[index];
          if (!s) return null;
          return (
            <li
              key={index}
              className={`flag flag-${side}`}
              style={{ left: dotAt(s.score, 4), '--row': row } as CSSProperties}
            >
              <span>
                {s.who} <strong>{publishedText(s)}</strong>
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
