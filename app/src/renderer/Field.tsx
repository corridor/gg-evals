import { type CSSProperties, useId, useState } from 'react';
import type { PublishedScore, RunResult } from '../shared/api';
import { attackShare, modelOf, percent, scoreText, share, withModel } from './format';
import { OutIcon } from './icons';
import { PublishedCard } from './PublishedScores';
import { at, band, dotAt, placeAmong, publishedPercent } from './published';
import { api, Whole } from './ui';

/** Past this many, the rest wait for a click, so that they don't push what follows off the page. */
const FIRST_ROWS = 10;

/**
 * The run on a line from 0 to 100%: a bar over where its score on the whole eval likely is, marked at what it scored.
 */
export function OwnRow({ result }: { result: RunResult }) {
  return (
    <div className="field">
      <Own result={result} />
      <FieldAxis />
    </div>
  );
}

function Own({ result, among = false }: { result: RunResult; among?: boolean }) {
  const scored = share(result);
  if (scored === null) return null;
  return (
    <div className="field-own">
      <span className="field-who">
        <span className="field-name">
          <Whole>{withModel(result.agent, modelOf(result))}</Whole>
        </span>
        <span className="field-setup">
          {among && <span className="chip">your run</span>}
          {scoreText(result)}
        </span>
      </span>
      <span className="field-plot">
        {result.likely && <span className="field-range" style={band(result.likely)} />}
        <span className="field-mark" style={{ left: at(scored) }} />
      </span>
      <span className="field-score">
        {/* As exact as the others are, or it could look out of its place. */}
        {among ? publishedPercent(scored) : percent(scored)}
        <AttackPart share={attackShare(result)} />
      </span>
    </div>
  );
}

interface Props {
  /** Best first. */
  published: PublishedScore[];
  /** The run to place among them, or null when it has no score or isn't on the tasks these were made on. */
  own: RunResult | null;
}

/**
 * Published scores on one line from 0 to 100%, a row each, with the run in its place among them. The run's range runs down through every row, so the scores
 * it can't be told apart from are the ones it crosses. Each row opens its source.
 */
export function Field({ published, own }: Props) {
  const [active, setActive] = useState<number | null>(null);
  const [all, setAll] = useState(false);
  const shown = all ? published : published.slice(0, FIRST_ROWS);
  const base = useId();
  const scored = own && share(own);
  const shade = own?.likely ?? null;
  const place = scored === null ? -1 : placeAmong(published, scored);
  const ownRow = own && scored !== null && (
    <li key="own" className="field-mine">
      <Own result={own} among />
    </li>
  );

  return (
    <div className="field">
      <ol className="field-rows published-list">
        {shown.map((s, i) => {
          const id = `${base}-${String(i)}`;
          const within = shade !== null && s.score >= shade[0] && s.score <= shade[1];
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
                  <span className="field-setup">
                    <Whole>{s.setup}</Whole>
                  </span>
                </span>
                <span className="field-plot">
                  {shade && <span className="field-shade" style={band(shade)} />}
                  <span className="field-dot" style={{ left: dotAt(s.score, 5.5) }} />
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
        {place >= shown.length && ownRow}
      </ol>
      {published.length > FIRST_ROWS && (
        <button
          type="button"
          className="text-button field-more"
          aria-expanded={all}
          onClick={() => {
            setAll(!all);
          }}
        >
          {all ? 'Show fewer' : `Show all ${String(published.length)} published scores`}
        </button>
      )}
      <FieldAxis />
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
