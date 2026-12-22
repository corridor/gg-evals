import { useEffect, useState } from 'react';
import type { LogText, RunResult, RunTranscript, TaskOutcome, TaskTranscript } from '../shared/api';
import { outcomeName } from './history';
import { ChevronIcon } from './icons';
import {
  FIRST_TASKS,
  keyOf,
  type Loaded,
  type Reads,
  readOf,
  readsToStart,
  retried,
  roleName,
  sameTask,
  scrolls,
  taskKeyOf,
  tokensLine,
} from './transcript';
import { api, Failure, formatCount } from './ui';

/**
 * Each task of a run, opening to what it asked, what the agent answered and how it was graded, read from the run's
 * log the first time one opens. Everything from the log is model output, so it is shown as plain text only.
 */
export function RunTasks({
  result,
  repo,
  inContainer = false,
}: {
  result: RunResult;
  repo: string;
  /** Each task ran in a container and was checked by its own tests. */
  inContainer?: boolean;
}) {
  const tasks = result.tasks ?? [];
  const log = result.log;
  const [all, setAll] = useState(false);
  const [reads, setReads] = useState<Reads>({ run: null, alone: {} });
  // The rows that are open, which are the only ones whose tasks are in the page.
  const [open, setOpen] = useState<string[]>([]);

  useEffect(() => {
    const start = readsToStart(reads, open);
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
  }, [reads, open, repo, log, tasks]);

  if (tasks.length === 0) return null;
  const shown = all ? tasks : tasks.slice(0, FIRST_TASKS);
  const again = (k: string) => {
    setReads((r) => retried(r, k));
  };

  return (
    <section className="run-tasks" aria-labelledby="run-tasks-title">
      <h2 id="run-tasks-title" className="run-tasks-title">
        Tasks
      </h2>
      <ul className="task-rows">
        {shown.map((t) => {
          const k = keyOf(t);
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
                  <code className="task-id">{t.id}</code>
                  {t.epoch !== null && <span className="muted">epoch {t.epoch}</span>}
                  <span className={`outcome ${t.outcome}`}>{outcomeName(t.outcome)}</span>
                  <ChevronIcon />
                </summary>
                {open.includes(k) && (
                  <TaskBody
                    task={t}
                    read={readOf(reads, k)}
                    inContainer={inContainer}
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

/** A task's row, opened: its read, how that went, or the task. Exported for the tests. */
export function TaskBody({
  task,
  read,
  onRetry,
  inContainer = false,
}: {
  task: TaskOutcome;
  read: Loaded<RunTranscript> | null;
  onRetry: () => void;
  inContainer?: boolean;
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
  return <Transcript task={t} inContainer={inContainer} />;
}

/** One task as the log has it. Exported for the tests. */
export function Transcript({
  task: t,
  inContainer = false,
}: {
  task: TaskTranscript;
  inContainer?: boolean;
}) {
  const tokens = tokensLine(t.tokens);
  // What Claude Code did in a container is whole in the run's folder, and only cut here.
  const recorded = t.stepsRecorded && !inContainer;
  return (
    <div className="task-body">
      <dl className="facts task-facts">
        <dt>Question</dt>
        <dd>
          <Plain text={t.input} label={`Question, task ${t.id}`} none="The log has no question." />
        </dd>
        <dt>Agent&apos;s answer</dt>
        <dd>
          <Plain text={t.answer} label={`Agent's answer, task ${t.id}`} none="No answer." />
        </dd>
        {!inContainer && (
          <>
            <dt>Expected</dt>
            <dd>
              <Plain
                text={t.target}
                label={`Expected answer, task ${t.id}`}
                none="The log has no expected answer."
              />
            </dd>
          </>
        )}
        <dt>Grade</dt>
        <dd>
          <span className={`outcome ${t.outcome}`}>{outcomeName(t.outcome)}</span>
        </dd>
        {t.score?.explanation && t.score.explanation.text.trim() !== '' ? (
          <>
            <dt>{inContainer ? 'What its tests said' : "Grader's reason"}</dt>
            <dd>
              <Plain
                text={t.score.explanation}
                label={`${inContainer ? 'What its tests said' : "Grader's reason"}, task ${t.id}`}
                end={inContainer}
              />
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
              <Plain text={t.error} label={`Error, task ${t.id}`} />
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
                    recorded={recorded}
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
                        recorded={recorded}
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
                      recorded={recorded}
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
  end = false,
}: {
  text: LogText | null;
  label: string;
  none?: string;
  recorded?: boolean;
  /** Whether a text that was cut is the end of the whole. */
  end?: boolean;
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
            : end
              ? 'The last 20,000 characters. The log has the rest.'
              : 'Cut at 20,000 characters. The log has the rest.'}
        </p>
      )}
    </>
  );
}
