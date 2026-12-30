import { useEffect, useMemo, useState } from 'react';
import type { LogText, RunResult, RunTranscript, TaskOutcome, TaskTranscript } from '../shared/api';
import { HowItWorks } from './HowItWorks';
import { endText } from './history';
import { ChevronIcon } from './icons';
import {
  type Asked,
  FIRST_TASKS,
  keyOf,
  type Loaded,
  questionsOf,
  type Reads,
  readOf,
  readsAhead,
  readsToStart,
  retried,
  roleName,
  sameTask,
  scrolls,
  taskKeyOf,
  tokensLine,
} from './transcript';
import { api, Failure, formatCount, Whole } from './ui';

/** What has been read of a run's log, for the rows that are `open`, and for every question when `ahead`. */
function useReads(repo: string, log: string, tasks: TaskOutcome[], open: string[], ahead: boolean) {
  const [reads, setReads] = useState<Reads>({ run: null, alone: {} });
  useEffect(() => {
    const start = readsToStart(reads, open, ahead);
    if (start.run) {
      setReads((r) => ({ ...r, run: 'loading' }));
      void api.showRun(repo, log, null).then((outcome) => {
        setReads((r) => ({ ...r, run: outcome }));
      });
    }
    for (const k of start.alone) {
      const t = tasks.find((x) => keyOf(x) === k);
      if (!t) continue;
      setReads((r) => ({ ...r, alone: { ...r.alone, [k]: 'loading' } }));
      void api.showRun(repo, log, taskKeyOf(t)).then((outcome) => {
        setReads((r) => ({ ...r, alone: { ...r.alone, [k]: outcome } }));
      });
    }
  }, [reads, open, ahead, repo, log, tasks]);
  const again = (k: string) => {
    setReads((r) => retried(r, k));
  };
  return { reads, again };
}

const NONE: never[] = [];

/** Each task's question by its key, once it is read, for a list of a run's tasks. */
export function useQuestions(
  repo: string,
  result: RunResult,
  questions: boolean,
): Map<string, Asked> {
  const tasks = result.tasks ?? NONE;
  const ahead = tasks.length > 0 && readsAhead(tasks.length, questions);
  const { reads } = useReads(repo, result.log, tasks, NONE, ahead);
  return useMemo(() => questionsOf(reads), [reads]);
}

/**
 * Each task of a run by its question, opening to what it asked, what the agent answered and how it was graded, read
 * from the run's log. Everything from the log is model output, so it is shown as plain text only.
 */
export function RunTasks({
  result,
  repo,
  questions = false,
}: {
  result: RunResult;
  repo: string;
  /** Whether the eval's tasks are plain questions, whose logs are small. */
  questions?: boolean;
}) {
  const tasks = result.tasks ?? NONE;
  const [all, setAll] = useState(false);
  // The rows that are open, which are the only ones whose tasks are in the page.
  const [open, setOpen] = useState<string[]>([]);
  const ahead = readsAhead(tasks.length, questions);
  const { reads, again } = useReads(repo, result.log, tasks, open, ahead && tasks.length > 0);

  const asked = useMemo(() => questionsOf(reads), [reads]);

  if (tasks.length === 0) return null;
  const shown = all ? tasks : tasks.slice(0, FIRST_TASKS);

  return (
    <section className="run-tasks" aria-labelledby="run-tasks-title">
      <h2 id="run-tasks-title" className="run-tasks-title">
        Tasks
      </h2>
      <p className="muted run-tasks-about">
        Each one is a question or a job your agent was given. Open one to see{' '}
        {result.graded > 0 ? 'its answer and grade' : 'what happened'}. <HowItWorks />
      </p>
      <ul className="task-rows">
        {shown.map((t, i) => {
          const k = keyOf(t);
          const known = asked.get(k);
          return (
            <li key={k} className="task-item">
              <details
                className="task-row"
                onToggle={(e) => {
                  const isOpen = e.currentTarget.open;
                  setOpen((o) =>
                    isOpen ? (o.includes(k) ? o : [...o, k]) : o.filter((x) => x !== k),
                  );
                  // Opened again after a read that failed, it is read again.
                  if (isOpen) again(k);
                }}
              >
                <summary>
                  <span className="task-name">
                    {known ? <Asks asked={known} id={t.id} /> : `Task ${formatCount(i + 1)}`}
                  </span>
                  {t.epoch !== null && <span className="muted">epoch {t.epoch}</span>}
                  <span className={`outcome ${t.outcome}`}>{endText(t)}</span>
                  <ChevronIcon />
                </summary>
                {open.includes(k) && (
                  <TaskBody
                    task={t}
                    read={readOf(reads, k)}
                    onRetry={() => {
                      again(k);
                    }}
                  />
                )}
              </details>
            </li>
          );
        })}
      </ul>
      {tasks.length > FIRST_TASKS && (
        <button
          type="button"
          className="text-button task-rows-more"
          aria-expanded={all}
          onClick={() => {
            if (all) {
              const first = new Set(tasks.slice(0, FIRST_TASKS).map(keyOf));
              setOpen((o) => o.filter((k) => first.has(k)));
            }
            setAll(!all);
          }}
        >
          {all ? 'Show fewer' : `Show all ${formatCount(tasks.length)} tasks`}
        </button>
      )}
    </section>
  );
}

export const TaskId = ({ id }: { id: string }) => (
  <code>
    <Whole>{id}</Whole>
  </code>
);

/** A task by its question, and by its id too when another asks the same. */
export function Asks({ asked, id }: { asked: Asked; id: string }) {
  return (
    <>
      {asked.question}
      {asked.repeated && <TaskId id={id} />}
    </>
  );
}

/** A task's row, opened: its read, how that went, or the task. Exported for the tests. */
export function TaskBody({
  task,
  read,
  onRetry,
}: {
  task: TaskOutcome;
  read: Loaded<RunTranscript> | null;
  onRetry: () => void;
}) {
  if (read === null || read === 'loading')
    return (
      <p className="task-body muted" role="status">
        Reading the run&apos;s log…
      </p>
    );
  if (!read.ok)
    return (
      <div className="task-body">
        <Failure outcome={read} />
        <button type="button" className="pill" onClick={onRetry}>
          Try again
        </button>
      </div>
    );
  const t = read.value.tasks.find((x) => sameTask(x, task));
  if (!t) return <p className="task-body muted">The run&apos;s log doesn&apos;t have this task.</p>;
  if (t.leftOut)
    return (
      <p className="task-body muted" role="status">
        Reading this task from the log…
      </p>
    );
  return <Transcript task={t} />;
}

/** One task as the log has it. Exported for the tests. */
export function Transcript({ task: t }: { task: TaskTranscript }) {
  const tokens = tokensLine(t.tokens);
  return (
    <div className="task-body">
      <dl className="facts task-facts">
        <dt>Question</dt>
        <dd>
          <Plain text={t.input} label={`Question, task ${t.id}`} none="The log has no question." />
        </dd>
        <dt>Id in the eval</dt>
        <dd>
          <code>{t.id}</code>
        </dd>
        <dt>Agent&apos;s answer</dt>
        <dd>
          <Plain text={t.answer} label={`Agent's answer, task ${t.id}`} none="No answer." />
        </dd>
        <dt>Expected</dt>
        <dd>
          <Plain
            text={t.target}
            label={`Expected answer, task ${t.id}`}
            none="The log has no expected answer."
          />
        </dd>
        <dt>Grade</dt>
        <dd>
          <span className={`outcome ${t.outcome}`}>{endText(t)}</span>
        </dd>
        {t.score?.explanation && t.score.explanation.text.trim() !== '' ? (
          <>
            <dt>Grader&apos;s reason</dt>
            <dd>
              <Plain text={t.score.explanation} label={`Grader's reason, task ${t.id}`} />
            </dd>
          </>
        ) : (
          t.score?.graderReply && (
            <>
              <dt>Grader&apos;s reply</dt>
              <dd>
                <Plain text={t.score.graderReply} label={`Grader's reply, task ${t.id}`} />
              </dd>
            </>
          )
        )}
        {t.error && (
          <>
            <dt>Error</dt>
            <dd>
              {t.failure ? (
                <div className="failure">
                  <p>
                    <strong>{t.failure.reason}</strong>
                  </p>
                  {t.failure.help && <p>{t.failure.help}</p>}
                  <details>
                    <summary>Full error</summary>
                    <Plain text={t.error} label={`Error, task ${t.id}`} />
                  </details>
                </div>
              ) : (
                <Plain text={t.error} label={`Error, task ${t.id}`} />
              )}
            </dd>
          </>
        )}
        {tokens && (
          <>
            <dt>Tokens</dt>
            <dd>{tokens}</dd>
          </>
        )}
      </dl>
      {(t.steps.length > 0 || t.stepsCut || t.stepsNotKept) && (
        <details className="disclosure task-steps">
          <summary className="pill">
            Steps ({formatCount(t.steps.length)}
            {t.stepsCut ? ' shown' : ''})
            <ChevronIcon />
          </summary>
          <ol className="log-steps">
            {t.steps.map((s, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: the messages never change order.
              <li key={i} className={`log-step log-step-${s.role}`}>
                <p className="log-step-who">
                  {roleName(s.role)}
                  {s.tool && <code> {s.tool}</code>}
                </p>
                {s.text && (s.text.cut || s.text.text.trim() !== '') && (
                  <Plain
                    text={s.text}
                    label={`Step ${String(i + 1)}, ${roleName(s.role)}, task ${t.id}`}
                    recorded={t.stepsRecorded}
                  />
                )}
                {s.toolCalls.map((c, j) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: the calls never change order.
                  <div key={j} className="tool-call">
                    <p className="log-step-who">
                      Calls <code>{c.name}</code>
                    </p>
                    {c.arguments && (
                      <Plain
                        text={c.arguments}
                        label={`Step ${String(i + 1)}, arguments of ${c.name}, task ${t.id}`}
                        recorded={t.stepsRecorded}
                      />
                    )}
                  </div>
                ))}
                {s.error && (
                  <div className="tool-error">
                    <p className="log-step-who">Failed</p>
                    <Plain
                      text={s.error}
                      label={`Step ${String(i + 1)}, error, task ${t.id}`}
                      recorded={t.stepsRecorded}
                    />
                  </div>
                )}
              </li>
            ))}
          </ol>
          {t.stepsCut && (
            <p className="muted">
              {t.stepsRecorded
                ? "Some of the agent's steps aren't shown here. The log has them."
                : 'The task had more messages than the app shows. The log has them all.'}
            </p>
          )}
          {t.stepsNotKept && (
            <p className="muted">
              Past its limits, gg-eval didn&apos;t keep some of the agent&apos;s steps.
            </p>
          )}
        </details>
      )}
    </div>
  );
}

/**
 * Text from the log, as it is: never markup, and links aren't made clickable. Long text scrolls in its box. A text
 * that was `recorded` was cut when gg-eval kept it, and the log doesn't have the rest.
 */
function Plain({
  text,
  label,
  none,
  recorded = false,
}: {
  text: LogText | null;
  label: string;
  none?: string;
  recorded?: boolean;
}) {
  // A text cut short is shown, and said to be, even if what is left of it is blank.
  if (text === null || (text.text.trim() === '' && !text.cut))
    return <span className="muted">{none ?? ''}</span>;
  const pre = <pre className="plain log-text">{text.text}</pre>;
  return (
    <>
      {scrolls(text.text) ? (
        // A box that scrolls takes the keyboard's focus, so that it can be scrolled without a mouse.
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrolling region has to be reachable by keyboard.
        <section className="log-box" aria-label={label} tabIndex={0}>
          {pre}
        </section>
      ) : (
        <div className="log-box">{pre}</div>
      )}
      {text.cut && (
        <p className="muted log-cut">
          {recorded
            ? 'Cut at 20,000 characters when it was kept.'
            : 'Cut at 20,000 characters. The log has the rest.'}
        </p>
      )}
    </>
  );
}
