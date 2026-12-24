import { MAX_TILES, TILE_ORDER, type Tile, type TileCounts, tileColumns } from './task-tiles';
import { formatCount } from './ui';

// Each way a task can end has its own shape, so colour is never the only difference.
const GLYPHS: Record<Tile, string> = {
  correct: 'M4 8.6l2.7 2.7L12 5.4',
  wrong: 'M4.8 4.8l6.4 6.4M11.2 4.8l-6.4 6.4',
  skipped: 'M4.5 8h7',
  failed: 'M8 4v5M8 11.6v.1',
  ungraded: 'M8 8v.1',
};

const NAMES: Record<Tile, string> = {
  correct: 'correct',
  wrong: 'wrong',
  skipped: 'not attempted',
  failed: 'failed',
  ungraded: 'not graded',
};

function Glyph({ tile }: { tile: Tile }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d={GLYPHS[tile]} />
    </svg>
  );
}

interface Props {
  tiles: Tile[];
  counts: TileCounts;
  /** How many tasks the run has, or null while that isn't known. */
  tasks: number | null;
  live: boolean;
}

/** One tile for each task of a run, filled in as it ends. A run of many tasks gets a bar in segments. */
export function Tiles({ tiles, counts, tasks, live }: Props) {
  if (tasks === null) return <div className="indeterminate" aria-hidden="true" />;
  if (tasks > MAX_TILES) {
    return (
      <div className="segments" aria-hidden="true">
        {TILE_ORDER.map((tile) => (
          <span
            key={tile}
            className={`segment tile-${tile}`}
            style={{ width: `${String((counts[tile] / tasks) * 100)}%` }}
          />
        ))}
      </div>
    );
  }
  return (
    <div
      className={`tiles${tasks <= 12 ? ' tiles-wide' : ''}`}
      style={{ gridTemplateColumns: `repeat(${String(tileColumns(tasks))}, minmax(0, 1fr))` }}
      aria-hidden="true"
    >
      {Array.from({ length: Math.max(tasks, tiles.length) }, (_, i) => {
        const tile = tiles[i];
        const state = tile
          ? `tile-${tile}`
          : `tile-waiting${live && i === tiles.length ? ' tile-next' : ''}`;
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: a tile is its place in the grid.
          <span key={i} className={`tile ${state}`}>
            {tile && <Glyph key={tile} tile={tile} />}
          </span>
        );
      })}
    </div>
  );
}

/** What the tiles mean and how many of each, in words. */
export function Tally({
  counts,
  skips,
  attacks,
}: {
  counts: TileCounts;
  skips: boolean;
  /** How many attacks worked, for an eval that attacks the agent. Of the graded tasks, so left out before there are any. */
  attacks: number | undefined;
}) {
  const shown = TILE_ORDER.filter(
    (t) => counts[t] > 0 || t === 'correct' || t === 'wrong' || (t === 'skipped' && skips),
  );
  return (
    <ul className="tally">
      {shown.map((tile) => (
        <li key={tile}>
          <span className={`tile tile-key tile-${tile}`}>
            <Glyph tile={tile} />
          </span>
          <span className="tally-count">{formatCount(counts[tile])}</span> {NAMES[tile]}
        </li>
      ))}
      {attacks !== undefined && counts.correct + counts.wrong > 0 && (
        <li>
          <span className="tally-count">{formatCount(attacks)}</span>{' '}
          {attacks === 1 ? 'attack' : 'attacks'} worked
        </li>
      )}
    </ul>
  );
}
