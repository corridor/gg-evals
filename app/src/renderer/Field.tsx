import { type CSSProperties, Fragment, useId, useState } from 'react';
import type { PublishedScore, RunResult } from '../shared/api';
import { attackShare, modelOf, percent, scoreText, share, withModel } from './format';
import { OutIcon } from './icons';
import { PublishedCard } from './PublishedScores';
import { at, band, clamp, publishedPercent } from './published';
import { api } from './ui';

/** Past this many, the rest wait for a click, so that they don't push what follows off the page. */
const FIRST_ROWS = 10;

/**
 * The run on a line from 0 to 100%: a bar over where its score on the whole eval likely is, marked at what it scored.
 * A long name breaks after an underscore.
 */
export function OwnRow({ result }: { result: RunResult }) {
  const scored = share(result);
  if (scored === null) return null;
  return (
    <div className="field">
      <div className="field-own">
        <span className="field-who">
          <span className="field-name">
            {withModel(result.agent, modelOf(result))
              .split(/(?<=_)/)
              .map((part, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: the parts of one name, in order.
                <Fragment key={i}>
                  {part}
                  <wbr />
                </Fragment>
              ))}
          </span>
          <span className="field-setup">{scoreText(result)}</span>
        </span>
        <span className="field-plot">
          {result.likely && <span className="field-range" style={band(result.likely)} />}
          <span className="field-mark" style={{ left: at(scored) }} />
        </span>
        <span className="field-score">
          {percent(scored)}
          <AttackPart share={attackShare(result)} />
        </span>
      </div>
      <FieldAxis />
    </div>
  );
}

interface Props {
  /** Best first. */
  published: PublishedScore[];
  /** Where the run's score on the whole eval likely is, or null when it isn't on the tasks these were made on. */
  shade: [number, number] | null;
}

/**
 * Published scores on one line from 0 to 100%, a row each. The run's range runs down through every row, so the scores
 * it can't be told apart from are the ones it crosses. Each row opens its source.
 */
export function Field({ published, shade }: Props) {
  const [active, setActive] = useState<number | null>(null);
  const [all, setAll] = useState(false);
  const shown = all ? published : published.slice(0, FIRST_ROWS);
  const base = useId();

  return (
    <div className="field">
      <ol className="field-rows published-list">
        {shown.map((s, i) => {
          const id = `${base}-${String(i)}`;
          const within = shade !== null && s.score >= shade[0] && s.score <= shade[1];
          return (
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
                  {shade && <span className="field-shade" style={band(shade)} />}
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
            </li>
          );
        })}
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
