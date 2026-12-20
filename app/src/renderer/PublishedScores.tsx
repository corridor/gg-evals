import { useId } from 'react';
import type { PublishedScore } from '../shared/api';
import { publishedPercent, readOnText, sourceHost } from './published';
import { api } from './ui';

/** The few words by the marks, so nobody takes them for a ranking. */
export const PUBLISHED_CAPTION = "Others' published scores, each from its own setup";

/** Who, the score, the setup, `also` and the date read, for one score or a few close together. */
export function PublishedCard({ scores, id }: { scores: PublishedScore[]; id?: string }) {
  return (
    <div className="published-card" role="tooltip" id={id}>
      {scores.map((s, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list, where the same name can appear twice.
        <div key={i} className="published-card-entry">
          <p className="published-card-who">
            <span className="name">{s.who}</span>{' '}
            <span className="published-card-score">{publishedPercent(s.score)}</span>
          </p>
          <p>{s.setup}</p>
          {s.also && <p>{s.also}</p>}
          <p className="published-card-read">
            {readOnText(s.readOn)} at {sourceHost(s.source)}
          </p>
        </div>
      ))}
    </div>
  );
}

interface ListProps {
  /** Best first. */
  scores: PublishedScore[];
  note: string | null;
  active: number | null;
  onActive: (index: number | null) => void;
}

/** Every published score for an eval, best first. Each row opens its source in the browser. */
export function PublishedList({ scores, note, active, onActive }: ListProps) {
  const base = useId();
  if (scores.length === 0) return null;
  return (
    <div className="published">
      <p className="published-caption">{PUBLISHED_CAPTION}</p>
      <ol className="published-list">
        {scores.map((s, i) => {
          const id = `${base}-${String(i)}`;
          return (
            // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list, where the same name can appear twice.
            <li key={i} className={active === i ? 'active' : undefined}>
              <button
                type="button"
                className="published-row"
                aria-describedby={id}
                onMouseEnter={() => {
                  onActive(i);
                }}
                onMouseLeave={() => {
                  onActive(null);
                }}
                onFocus={() => {
                  onActive(i);
                }}
                onBlur={() => {
                  onActive(null);
                }}
                onClick={() => void api.openLink(s.source)}
              >
                <span className="published-score">{publishedPercent(s.score)}</span>
                <span className="published-who">{s.who}</span>
                <span className="published-setup">{s.setup}</span>
                <span className="published-source">{sourceHost(s.source)} ↗</span>
              </button>
              <div className="published-row-card" hidden={active !== i}>
                <PublishedCard scores={[s]} id={id} />
              </div>
            </li>
          );
        })}
      </ol>
      {note && <p className="published-note">{note}</p>}
    </div>
  );
}
