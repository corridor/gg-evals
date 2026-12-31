import type { PublishedScore } from '../shared/api';
import { publishedPercent, readOnText, sourceHost } from './published';

/** The few words by the marks, so nobody takes them for a ranking. */
const PUBLISHED_CAPTION = 'Published scores, each from its own setup';

/** With what they were made on, when it isn't the eval's tasks here. */
export const publishedCaption = (tasks: string | undefined): string =>
  tasks === undefined ? PUBLISHED_CAPTION : `${PUBLISHED_CAPTION}: ${tasks}`;

/** The same under a heading that says they are published. */
export const setupsSay = (tasks: string | undefined): string =>
  `Each from its own setup${tasks === undefined ? '' : `: ${tasks}`}`;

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
          {s.attacksWorked !== undefined && (
            <p>{publishedPercent(s.attacksWorked)} of attacks worked, lower is better</p>
          )}
          <p className="published-card-read">
            {readOnText(s.readOn)} at {sourceHost(s.source)}
          </p>
        </div>
      ))}
    </div>
  );
}
