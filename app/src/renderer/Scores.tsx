import { type CatalogEntry, FIRST_LOOK, type RunResult } from '../shared/api';
import { Field, OwnRow } from './Field';
import { failedAttacksText, likelyText, rangeSays } from './format';
import { graderNote } from './grader';
import { noScoreCounts, noScoreText } from './history';
import { publishedCaption } from './PublishedScores';
import { bestFirst, comparable, countWithin } from './published';
import { formatCount, Whole } from './ui';

/** The run's own score and how far to trust it. */
export function YourRun({
  result: r,
  ran = 0,
  title = 'Your run',
}: {
  result: RunResult;
  /** How many tasks ended, for a run watched here. */
  ran?: number;
  title?: string;
}) {
  const failed = failedAttacksText(r.errors.length, r.attacks?.failed);
  if (!r.likely)
    return (
      <div className="likely">
        <p>{r.failures?.length ? noScoreCounts(r, ran) : noScoreText(r, ran)}</p>
        {failed && <p>{failed}</p>}
      </div>
    );
  return (
    <section className="result-part" aria-labelledby="your-run">
      <h2 id="your-run">
        {title}
        {r.graded < FIRST_LOOK && (
          <span className="chip">first look: fewer than {FIRST_LOOK} tasks</span>
        )}
      </h2>
      <OwnRow result={r} />
      <div className="likely">
        <p>{rangeSays(r.likely, r.graded, r.evalTasks)}</p>
        {r.attacks?.likely && (
          <p>
            The attack worked on {formatCount(r.attacks.worked)} of {formatCount(r.graded)}. On the
            whole eval, {likelyText(r.attacks.likely)}. Lower is better.{failed && ` ${failed}`}
          </p>
        )}
      </div>
    </section>
  );
}

/** Other people's scores, apart from the run's, with what stands in the way of comparing them. */
export function PublishedResults({
  result: r,
  entry,
}: {
  result: RunResult | null;
  entry: CatalogEntry;
}) {
  const published = comparable(entry);
  const within = r?.likely ? countWithin(published, r.likely) : 0;
  const grader = r === null || r.grader === null ? null : graderNote(r.grader, r.publishedGrader);
  return (
    <section className="result-part" aria-labelledby="published-results">
      <h2 id="published-results">Published results</h2>
      <p className="published-caption">{publishedCaption(entry.publishedTasks)}</p>
      {r?.likely && published.length > 0 && (
        <p>
          {within === 0
            ? "None is inside your run's range."
            : `${formatCount(within)} of ${formatCount(published.length)} ${within === 1 ? 'is' : 'are'} inside your run's range, the shaded part, so your run can't be told apart from ${within === 1 ? 'it' : 'them'}.`}
        </p>
      )}
      {grader && (
        <p className="grader-note">
          <Whole>{grader}</Whole>
        </p>
      )}
      <Field
        published={bestFirst(entry.published)}
        shade={entry.publishedTasks === undefined ? (r?.likely ?? null) : null}
      />
      {entry.publishedNote && <p className="published-note">{entry.publishedNote}</p>}
    </section>
  );
}
