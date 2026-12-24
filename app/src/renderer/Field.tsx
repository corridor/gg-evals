import { type CSSProperties, useId, useState } from 'react';
import type { PublishedScore, RunResult } from '../shared/api';
import { attackShare, percent, scoreText, share } from './format';
import { OutIcon } from './icons';
import { PUBLISHED_CAPTION, PublishedCard } from './PublishedScores';
import { at, band, clamp, placeAmong, publishedPercent } from './published';
import { api } from './ui';

interface Props {
  /** Best first. */
  published: PublishedScore[];
  note: string | null;
  /** The run to place among them. */
  result?: RunResult | null;
}

/**
 * Published scores on one line from 0 to 100%, a row each, with the run in its place among them. Where the run's whole
 * score likely is runs down through every row, so the scores it can't be told apart from are the ones it crosses.
 * Each row opens its source.
 */
export function Field({ published, note, result = null }: Props) {
  const [active, setActive] = useState<number | null>(null);
  const base = useId();
  const scored = result ? share(result) : null;
  if (published.length === 0 && scored === null) return null;

  const likely = result?.likely ?? null;
  const own = result && scored !== null ? { result, scored } : null;
  const place = own ? placeAmong(published, own.scored) : -1;
  const ownRow = own && (
    <li key="own" className="field-own">
      <span className="field-who">
        <span className="field-name">{own.result.agent}</span>
        <span className="field-setup">{scoreText(own.result)}</span>
      </span>
      <span className="field-plot">
        {likely && <span className="field-shade" style={band(likely)} />}
        {likely && <span className="field-range" style={band(likely)} />}
        <span className="field-mark" style={{ left: at(own.scored) }} />
      </span>
      <span className="field-score">
        {percent(own.scored)}
        <AttackPart share={result && attackShare(result)} />
      </span>
    </li>
  );

  return (
    <div className="field">
      {published.length > 0 && <p className="published-caption">{PUBLISHED_CAPTION}</p>}
      <ol className={`field-rows${published.length > 0 ? ' published-list' : ''}`}>
        {published.map((s, i) => {
          const id = `${base}-${String(i)}`;
          const within = likely !== null && s.score >= likely[0] && s.score <= likely[1];
          return [
            i === place && ownRow,
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list, where the same name can appear twice.
            <li key={i} className={active === i ? 'active' : undefined}>
              <button
                type="button"
                className={`field-row${within ? ' within' : ''}`}
                aria-describedby={id}
                onMouseEnter={() => {
                  setActive(i);
                }}
                onMouseLeave={() => {
                  setActive(null);
                }}
                onFocus={(e) => {
                  if (e.currentTarget.matches(':focus-visible')) setActive(i);
                }}
                onBlur={() => {
                  setActive(null);
                }}
                onClick={() => void api.openLink(s.source)}
              >
                <span className="field-who">
                  <span className="field-name">
                    {s.who}
                    <OutIcon />
                  </span>
                  <span className="field-setup">{s.setup}</span>
                </span>
                <span className="field-plot">
                  {likely && <span className="field-shade" style={band(likely)} />}
                  <span className="field-dot" style={{ left: at(clamp(s.score)) }} />
                </span>
                <span className="field-score">
                  {publishedPercent(s.score)}
                  <AttackPart share={s.attacksWorked ?? null} />
                </span>
              </button>
              <div className="field-card" hidden={active !== i}>
                <PublishedCard scores={[s]} id={id} />
              </div>
            </li>,
          ];
        })}
        {place === published.length && ownRow}
      </ol>
      <FieldAxis />
      {note && published.length > 0 && <p className="published-note">{note}</p>}
    </div>
  );
}

/** The share of attacks that worked, under the score, for an eval that attacks the agent. */
const AttackPart = ({ share }: { share: number | null }) =>
  share !== null && <span className="field-attacks">attacks {publishedPercent(share)}</span>;

const MARKS = [0, 0.25, 0.5, 0.75, 1];

function FieldAxis() {
  return (
    <div className="field-axis" aria-hidden="true">
      <span className="field-plot">
        {MARKS.map((m) => (
          <span key={m} style={{ left: at(m) } satisfies CSSProperties}>
            {percent(m)}
          </span>
        ))}
      </span>
    </div>
  );
}
