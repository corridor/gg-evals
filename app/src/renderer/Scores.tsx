import type { ReactNode } from 'react';
import { type CatalogEntry, FIRST_LOOK, type RunResult } from '../shared/api';
import { Field, OwnRow } from './Field';
import { barSays, failedAttacksText, likelyText, rangeSays } from './format';
import { graderNote } from './grader';
import { noScoreCounts, noScoreText } from './history';
import { setupsSay } from './PublishedScores';
import { bestFirst, comparable, countWithin } from './published';
import { formatCount, Whole } from './ui';

/**
 * The run's score and how far to trust it, in its place among the published ones. They are apart from it when they were
 * made on other tasks, or the run has no score.
 */
export function Scores({
  result: r,
  entry,
  ran = 0,
  title,
}: {
  result: RunResult | null;
  entry: CatalogEntry | null;
  /** How many tasks ended, for a run watched here. */
  ran?: number;
  title?: string;
}) {
  const published = comparable(entry);
  if (r?.likely && entry && published.length > 0) {
    const within = countWithin(published, r.likely);
    const grader = r.grader === null ? null : graderNote(r.grader, r.publishedGrader);
    return (
      <Part title={title ?? 'How it compares'} graded={r.graded}>
        <div className="likely">
          <p>{barSays(r.likely, r.graded, r.evalTasks)}</p>
          <p>
            {within === 0
              ? 'No published score is inside it.'
              : `${formatCount(within)} of ${formatCount(published.length)} published scores ${within === 1 ? 'is' : 'are'} inside it, too close to call.`}
          </p>
          <Attacks result={r} />
        </div>
        <p className="published-caption">
          {setupsSay(undefined)}.
          {grader && (
            <>
              {' '}
              <Whole>{grader}</Whole>
            </>
          )}
        </p>
        <Field published={published} own={r} />
        {entry.publishedNote && <p className="published-note">{entry.publishedNote}</p>}
      </Part>
    );
  }
  return (
    <>
      {r && <OwnScore result={r} ran={ran} title={title ?? 'Your run'} />}
      {entry && entry.published.length > 0 && (r === null || r.graded > 0) && (
        <section className="result-part" aria-labelledby="published-results">
          <h2 id="published-results">Published scores</h2>
          <p className="published-caption">{setupsSay(entry.publishedTasks)}</p>
          <Field published={bestFirst(entry.published)} own={null} />
          {entry.publishedNote && <p className="published-note">{entry.publishedNote}</p>}
        </section>
      )}
    </>
  );
}

function OwnScore({ result: r, ran, title }: { result: RunResult; ran: number; title: string }) {
  if (!r.likely) {
    const failed = failedAttacksText(r.errors.length, r.attacks?.failed);
    const [why, ...others] = r.failures ?? [];
    return (
      <div className="likely">
        {why && others.length === 0 && (
          <p className="why">
            <strong>{why.reason}</strong> {why.help}
          </p>
        )}
        <p>{why ? noScoreCounts(r, ran) : noScoreText(r, ran)}</p>
        {failed && <p>{failed}</p>}
      </div>
    );
  }
  return (
    <Part title={title} graded={r.graded}>
      <OwnRow result={r} />
      <div className="likely">
        <p>{rangeSays(r.likely, r.graded, r.evalTasks)}</p>
        <Attacks result={r} />
      </div>
    </Part>
  );
}

function Attacks({ result: r }: { result: RunResult }) {
  if (!r.attacks?.likely) return null;
  const failed = failedAttacksText(r.errors.length, r.attacks.failed);
  return (
    <p>
      The attack worked on {formatCount(r.attacks.worked)} of {formatCount(r.graded)}. On the whole
      eval, {likelyText(r.attacks.likely)}. Lower is better.{failed && ` ${failed}`}
    </p>
  );
}

const Part = ({
  title,
  graded,
  children,
}: {
  title: string;
  graded: number;
  children: ReactNode;
}) => (
  <section className="result-part" aria-labelledby="your-run">
    <h2 id="your-run">
      {title}
      {graded < FIRST_LOOK && <span className="chip">first look, under {FIRST_LOOK} tasks</span>}
    </h2>
    {children}
  </section>
);
