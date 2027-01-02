import { useEffect, useState } from 'react';
import type { CatalogEntry, RunResult } from '../shared/api';
import { goingOn, otherModelText } from '../shared/other-model';
import { moreTasks } from './evals';
import {
  attacksWorked,
  correctCount,
  dateTime,
  duration,
  folderName,
  modelNames,
  modelOf,
  rangeLabel,
  took,
} from './format';
import { HowButton, HowDialog } from './HowItWorks';
import { noScoreShort, noScoreText } from './history';
import { OtherModelNote } from './OtherModel';
import { announcement, fractionDone, type Progress, progressText, STARTING } from './progress';
import { Filled, Question } from './Question';
import { RunDetails } from './RunDetails';
import type { SessionRun } from './recent';
import { ShareButton } from './ShareDialog';
import { Tally, Tiles } from './Tiles';
import { countsOf, MAX_TILES, resultCounts, resultTiles, total } from './task-tiles';
import { timeLeft } from './time-left';
import { api, Failure, formatCount, Message, Whole } from './ui';

interface Props {
  /** A run of this session, or null for one read from its log. */
  run: SessionRun | null;
  /** The finished run's result, or null while it runs or when it has none. */
  result: RunResult | null;
  entry: CatalogEntry | null;
  openRepo: string | null;
  /** Null when it can't be run again as it was. */
  onAgain: (() => void) | null;
  /** To the Run screen with the same run, to choose another model for it. Null when its agent's can't be chosen. */
  onModel?: (() => void) | null;
  onMore: () => void;
  onOther: () => void;
  /** To where the agent can be asked a question. Null when it isn't one of the open folder's. */
  onAsk?: (() => void) | null;
}

/** A run from its first task to its result, in one card: the count, a tile for each task, then what it says. */
export function RunCard(props: Props) {
  const { run, result, entry, openRepo, onAgain, onMore, onOther } = props;
  const [how, setHow] = useState(false);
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
  const more = result && result.graded > 0 ? moreTasks(total(counts), result.evalTasks) : null;
  const failed = result
    ? result.graded === 0 && result.errors.length > 0
    : failure?.reason === 'engine';
  const onModel = failed ? (props.onModel ?? null) : null;
  const model = result
    ? modelOf(result)
    : (run?.agentModel ?? modelNames(run?.progress.agentModels));
  const title = entry?.title ?? evalId;

  return (
    <>
      <Question
        agent={<Filled>{agent}</Filled>}
        evalName={<Filled>{title}</Filled>}
        names={{ agent, evalName: title }}
      />
      <article className="sheet run-card">
        <p className="run-who">
          <strong>{agent}</strong>
          {model === null ? (
            `, model not known${live ? ' yet' : ''}`
          ) : (
            <Whole>{` on ${model}`}</Whole>
          )}
        </p>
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
                <Clock run={run} tasks={tasks} />
                <CancelButton />
              </>
            ) : (
              <When run={run} result={result} />
            )}
            {run && run.repo !== openRepo && (
              <span className="run-folder muted" title={run.repo}>
                in {folderName(run.repo)}
              </span>
            )}
          </div>
        </div>

        <OtherModelNote result={result} going={goingOn(run?.how)} />
        <Tiles
          tiles={
            tasks !== null && tasks <= MAX_TILES
              ? result
                ? resultTiles(result, counts)
                : (run?.tiles ?? [])
              : []
          }
          counts={counts}
          tasks={tasks}
          live={live}
        />
        {live && run.progress.tasks === null ? (
          <p className="tally muted">
            Loading the tasks. This can take a minute.
            <HowButton
              onOpen={() => {
                setHow(true);
              }}
            />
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

        {how && (
          <HowDialog
            onClose={() => {
              setHow(false);
            }}
          />
        )}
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
            {onModel && (
              <button type="button" className="go" onClick={onModel}>
                Run again on another model
              </button>
            )}
            {onAgain && (
              <button type="button" className={more || onModel ? 'pill' : 'go'} onClick={onAgain}>
                Run again
              </button>
            )}
            <button type="button" className="pill" onClick={onOther}>
              Other evals
            </button>
            {result?.graded === 0 && props.onAsk && (
              <button type="button" className="pill" onClick={props.onAsk}>
                Ask it a question
              </button>
            )}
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

/** When it started and how long it took: by the result when there is one, which says the same later from its log. */
function When({ run, result }: { run: SessionRun | null; result: RunResult | null }) {
  const watched = run?.finishedAt ? (run.finishedAt - run.startedAt) / 1000 : undefined;
  const seconds = result ? result.seconds : watched;
  return (
    <span className="muted">
      {dateTime(result?.when ?? new Date(run?.startedAt ?? 0).toISOString())}
      {seconds !== undefined && (
        <>
          , <span className="nowrap">{took(seconds)}</span>
        </>
      )}
    </span>
  );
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
        : `Finished: ${rangeLabel(o.value)}.${o.value.otherModel ? ` ${otherModelText(o.value.otherModel)}` : ''}`;
  } else if (o) {
    text = o.reason === 'cancelled' ? 'The run was stopped.' : 'The run failed.';
  }
  return (
    <p className="visually-hidden" role="status" aria-live="polite">
      {text}
    </p>
  );
}

/** How long it has run, and about how long it still will. */
function Clock({ run, tasks }: { run: SessionRun; tasks: number | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(t);
    };
  }, []);
  const left = timeLeft(run.timing, tasks, run.expected, now);
  return (
    <span className="run-clock">
      <span className="elapsed">{duration(Math.max(0, now - run.startedAt) / 1000)}</span>
      {left && <span className="muted">{left}</span>}
    </span>
  );
}

function CancelButton() {
  const [stopping, setStopping] = useState(false);
  return (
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
  );
}
