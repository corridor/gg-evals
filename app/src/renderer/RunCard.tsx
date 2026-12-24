import { useEffect, useState } from 'react';
import type { CatalogEntry, RunResult } from '../shared/api';
import { moreTasks } from './evals';
import { attacksWorked, correctCount, dateTime, folderName, rangeLabel } from './format';
import { graderNote } from './grader';
import { noScoreShort, noScoreText } from './history';
import { announcement, fractionDone, type Progress, progressText, STARTING } from './progress';
import { Filled, Question } from './Question';
import { RunDetails } from './RunDetails';
import type { SessionRun } from './recent';
import { ShareButton } from './ShareDialog';
import { Tally, Tiles } from './Tiles';
import { countsOf, MAX_TILES, nextTiles, resultCounts, total } from './task-tiles';
import { api, Failure, formatCount, Message } from './ui';

interface Props {
  /** A run of this session, or null for one read from its log. */
  run: SessionRun | null;
  /** The finished run's result, or null while it runs or when it has none. */
  result: RunResult | null;
  entry: CatalogEntry | null;
  openRepo: string | null;
  /** Null when it can't be run again as it was. */
  onAgain: (() => void) | null;
  onMore: () => void;
  onOther: () => void;
}

/** A run from its first task to its result, in one card: the count, a tile for each task, then what it says. */
export function RunCard({ run, result, entry, openRepo, onAgain, onMore, onOther }: Props) {
  const evalId = run?.evalId ?? result?.evalId ?? '';
  const agent = run?.agent ?? result?.agent ?? '';
  const live = run !== null && run.outcome === null;
  const counts = result
    ? resultCounts(result, run?.progress.done)
    : countsOf(run?.progress ?? STARTING);
  // Before the engine says how many tasks it loaded, what was asked for holds their place.
  const asked = run ? (run.tasks === 'all' ? (entry?.tasks ?? null) : run.tasks) : null;
  const tasks = result ? total(counts) : (run?.progress.tasks ?? asked);
  const failure = run?.outcome && !run.outcome.ok ? run.outcome : null;
  const more = result ? moreTasks(total(counts), result.evalTasks) : null;
  const note = result
    ? result.grader !== null && graderNote(result.grader, result.publishedGrader)
    : run && graderNote(run.grader, entry?.publishedGrader ?? null);

  return (
    <>
      <Question
        agent={<Filled>{agent}</Filled>}
        evalName={<Filled>{entry?.title ?? evalId}</Filled>}
      />
      <article className="sheet run-card">
        <div className="run-top">
          <Count
            progress={run?.progress ?? null}
            result={result}
            stopped={failure !== null}
            tasks={tasks}
          />
          <div className="run-side">
            {run && live ? (
              <>
                <Elapsed since={run.startedAt} />
                <CancelButton slowly={entry?.kind === 'container'} />
              </>
            ) : (
              <span className="muted">{when(run, result)}</span>
            )}
            {run && run.repo !== openRepo && (
              <span className="muted" title={run.repo}>
                in {folderName(run.repo)}
              </span>
            )}
          </div>
        </div>

        <Tiles
          tiles={tasks !== null && tasks <= MAX_TILES ? nextTiles(run?.tiles ?? [], counts) : []}
          counts={counts}
          tasks={tasks}
          live={live}
        />
        {live && run.progress.tasks === null ? (
          <p className="tally muted">
            {run.progress.images
              ? `Downloading the tasks' images, before anything is billed: ${formatCount(run.progress.images.done)} of ${formatCount(run.progress.images.of)} are here`
              : "Loading the eval's tasks, which can take a minute"}
          </p>
        ) : (
          <Tally
            counts={counts}
            skips={
              result
                ? result.scores.some((s) => s.name === 'not_attempted')
                : run?.progress.notAttempted != null
            }
            attacks={result ? result.attacks?.worked : run?.progress.attacksWorked}
          />
        )}

        {note && <p className="grader-note">{note}</p>}
        {run && live && <ProgressBar progress={run.progress} />}
        {run && <Announcer run={run} />}
        {failure && <Failure outcome={failure} />}
        {run?.outcome?.ok && run.outcome.warning && (
          <Message tone="warning">
            <pre className="plain">{run.outcome.warning}</pre>
          </Message>
        )}
        {result && (
          <RunDetails
            result={result}
            entry={entry}
            ran={run?.progress.done}
            repo={run?.repo ?? openRepo}
          />
        )}

        {!live && (
          <footer className="sheet-foot">
            {onAgain && (
              <button type="button" className={more ? 'pill' : 'go'} onClick={onAgain}>
                Run again
              </button>
            )}
            <button type="button" className="pill" onClick={onOther}>
              Other evals
            </button>
            {result && (run?.repo ?? openRepo) && (
              <ShareButton result={result} repo={run?.repo ?? openRepo ?? ''} />
            )}
            {more && (
              <button type="button" className="go" onClick={onMore}>
                {more === 'all'
                  ? `Run all ${formatCount(result?.evalTasks ?? 0)} tasks`
                  : `Run ${formatCount(more)} tasks`}
              </button>
            )}
          </footer>
        )}
      </article>
    </>
  );
}

function when(run: SessionRun | null, result: RunResult | null): string {
  const at = dateTime(result?.when ?? new Date(run?.startedAt ?? 0).toISOString());
  return run?.finishedAt ? `${at}, took ${elapsed(run.finishedAt - run.startedAt)}` : at;
}

/** The very large number: tasks done while it runs, then the score, in the same place. */
function Count({
  progress,
  result,
  stopped,
  tasks,
}: {
  progress: Progress | null;
  result: RunResult | null;
  stopped: boolean;
  tasks: number | null;
}) {
  if (result && result.graded === 0) {
    return (
      <p className="count">
        <span className="number none">No score</span>
        <span className="count-of">{noScoreShort(result, progress?.done)}</span>
      </p>
    );
  }
  if (result) {
    const correct = correctCount(result);
    return (
      <p className="count">
        <span className="number">{formatCount(correct ?? result.graded)}</span>
        <span className="count-of">
          {correct === null ? 'graded' : `of ${formatCount(result.graded)} correct`}
          {result.attacks && `, ${attacksWorked(result.attacks.worked)}`}
          {result.attacks &&
            result.errors.length > 0 &&
            `, ${formatCount(result.errors.length)} failed`}
        </span>
      </p>
    );
  }
  return (
    <p className="count">
      <span className="number" key={progress?.done}>
        {formatCount(progress?.done ?? 0)}
      </span>
      <span className="count-of">
        {tasks === null ? 'done' : `of ${formatCount(tasks)} done`}
        {stopped && ' when it stopped'}
      </span>
    </p>
  );
}

function ProgressBar({ progress: p }: { progress: Progress }) {
  if (p.tasks === null || fractionDone(p) === null) return null;
  return (
    <div
      className="visually-hidden"
      role="progressbar"
      aria-label="Tasks done"
      aria-valuemin={0}
      aria-valuemax={p.tasks}
      aria-valuenow={p.done}
      aria-valuetext={`${formatCount(p.done)} of ${formatCount(p.tasks)} tasks done`}
    />
  );
}

/** Tells a screen reader how the run is going, politely and only at each milestone, then how it ended. */
function Announcer({ run }: { run: SessionRun }) {
  const step = announcement(run.progress);
  const [said, setSaid] = useState({ step, text: progressText(run.progress) });
  if (step !== said.step) setSaid({ step, text: progressText(run.progress) });
  const o = run.outcome;
  let text = said.text;
  if (o?.ok) {
    text =
      o.value.graded === 0
        ? `Finished. ${noScoreText(o.value, run.progress.done)}`
        : `Finished: ${rangeLabel(o.value)}.`;
  } else if (o) {
    text = o.reason === 'cancelled' ? 'The run was stopped.' : 'The run failed.';
  }
  return (
    <p className="visually-hidden" role="status" aria-live="polite">
      {text}
    </p>
  );
}

function elapsed(ms: number): string {
  const s = Math.floor(ms / 1000);
  const m = Math.floor(s / 60);
  return m > 0 ? `${String(m)} min ${String(s % 60)} s` : `${String(s)} s`;
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(t);
    };
  }, []);
  return <span className="elapsed">{elapsed(Math.max(0, now - since))}</span>;
}

/** `slowly` for a run in containers, which has stopped once they are removed. */
function CancelButton({ slowly }: { slowly: boolean }) {
  const [stopping, setStopping] = useState(false);
  return (
    <>
      <button
        type="button"
        className="pill"
        disabled={stopping}
        onClick={() => {
          setStopping(true);
          void api.cancelRun();
        }}
      >
        {stopping ? 'Stopping…' : 'Cancel'}
      </button>
      {slowly && (
        <span className="muted" role="status">
          {stopping && 'Removing its containers, which can take a few minutes'}
        </span>
      )}
    </>
  );
}
