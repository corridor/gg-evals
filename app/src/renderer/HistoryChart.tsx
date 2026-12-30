import type { CSSProperties } from 'react';
import type { PublishedScore, RunResult } from '../shared/api';
import { attackShare, likelyText, percent, rangeLabel, share, shortDate } from './format';
import { clamp, publishedText } from './published';
import { formatCount } from './ui';

const LINES = [0, 0.25, 0.5, 0.75, 1];
/** Past this many runs, only some have their date under them. */
const DATED = 10;

/** From the bottom of the plot, as a length CSS can use. */
const up = (fraction: number): string => `${String(clamp(fraction) * 100)}%`;

interface Props {
  /** Newest first, as the engine lists them. */
  runs: RunResult[];
  published: PublishedScore[];
  /** Logs of the runs picked to compare, drawn ringed. */
  picked: string[];
}

/**
 * Every run of an agent on an eval over time, oldest on the left: a dot at what it scored and a bar through where the
 * whole eval's score likely was. Published scores are short marks on the right edge, for the level they reached.
 */
export function HistoryChart({ runs, published, picked }: Props) {
  const oldestFirst = [...runs].reverse();
  const every = Math.ceil(oldestFirst.length / DATED);
  const newest = runs[0];
  const scored = newest ? share(newest) : null;
  const label = `${formatCount(runs.length)} ${runs.length === 1 ? 'run' : 'runs'}${
    newest && scored !== null && newest.likely
      ? `; the newest ${newest.attacks ? rangeLabel(newest) : `${percent(scored)}, ${likelyText(newest.likely)}`}`
      : ''
  }`;

  return (
    <div className="history-chart" role="img" aria-label={label}>
      <div className="history-plot">
        {LINES.map((l) => (
          <span key={l} className="history-line" style={{ bottom: up(l) }}>
            <span>{percent(l)}</span>
          </span>
        ))}
        <div className="history-runs">
          {oldestFirst.map((r, i) => {
            const s = share(r);
            const attacked = attackShare(r);
            const last = i === oldestFirst.length - 1;
            return (
              <div
                key={r.log}
                className={`history-run${last ? ' newest' : ''}${picked.includes(r.log) ? ' picked' : ''}`}
              >
                {r.likely && s !== null ? (
                  <>
                    <span
                      className="history-range"
                      style={{ bottom: up(r.likely[0]), top: up(1 - r.likely[1]) }}
                    />
                    <span className="history-dot" style={{ bottom: up(s) }} />
                    {attacked !== null && (
                      <span className="history-attacks" style={{ bottom: up(attacked) }} />
                    )}
                  </>
                ) : (
                  <span className="history-none" title="no score">
                    ×
                  </span>
                )}
                {(last || (oldestFirst.length - 1 - i) % every === 0) && (
                  <span className="history-date">{shortDate(r.when)}</span>
                )}
              </div>
            );
          })}
        </div>
        <div className="history-published">
          {published.map((p, i) => (
            <span
              // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list, where names can repeat.
              key={i}
              className="history-tick"
              style={{ bottom: `clamp(4px, ${up(p.score)}, 100% - 4px)` } satisfies CSSProperties}
              title={`${p.who} ${publishedText(p)}`}
            />
          ))}
        </div>
      </div>
      {newest?.attacks && (
        <p className="history-caption">
          The hollow squares are the share of attacks that worked, where lower is better.
        </p>
      )}
      {published.length > 0 && (
        <p className="history-caption">
          The marks on the right edge are others&apos; published scores.
        </p>
      )}
    </div>
  );
}
