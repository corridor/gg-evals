import { useState } from 'react';
import type {
  LogText,
  Outcome,
  RunResult,
  RunTranscript,
  TaskOutcome,
  TaskTranscript,
} from '../shared/api';
import { outcomeName } from './history';
import { ChevronIcon } from './icons';
import { FIRST_TASKS, roleName, sameTask, scrolls, taskKeyOf, tokensLine } from './transcript';
import { api, Failure, formatCount } from './ui';

type Loaded<T> = Outcome<T> | 'loading';

/**
 * Each task of a run, opening to what it asked, what the agent answered and how it was graded, read from the run's
 * log the first time one opens. Everything from the log is model output, so it is shown as plain text only.
 */
export function RunTasks({ result, repo }: { result: RunResult; repo: string }) {
  const tasks = result.tasks ?? [];
  const [all, setAll] = useState(false);
  const [run, setRun] = useState<Loaded<RunTranscript> | null>(null);
  // Tasks the run had too much to send with the others, each read alone.
  const [alone, setAlone] = useState<Record<string, Loaded<RunTranscript>>>({});
  if (tasks.length === 0) return null;

  const keyOf = (t: Pick<TaskOutcome, 'id' | 'epoch'>) => `${t.id}\u0000${String(t.epoch ?? 1)}`;
  const opened = (t: TaskOutcome) => {
    if (run === null) {
      setRun('loading');
      void api.showRun(repo, result.log, null).then(setRun);
      return;
    }
    const found = run !== 'loading' && run.ok ? run.value.tasks.find((x) => sameTask(x, t)) : null;
    if (found?.leftOut && alone[keyOf(t)] === undefined) {
      setAlone((a) => ({ ...a, [keyOf(t)]: 'loading' }));
      void api.showRun(repo, result.log, taskKeyOf(t)).then((outcome) => {
        setAlone((a) => ({ ...a, [keyOf(t)]: outcome }));
      });
    }
  };
  const shown = all ? tasks : tasks.slice(0, FIRST_TASKS);

  return (
    <section className="run-tasks" aria-labelledby="run-tasks-title">
      <h2 id="run-tasks-title" className="run-tasks-title">
        Tasks
      </h2>
      <ul className="task-rows">
        {shown.map((t) => (
          <li key={keyOf(t)} className="task-item">
            <details
              className="task-row"
              onToggle={(e) => {
                if (e.currentTarget.open) opened(t);
              }}
            >
              <summary>
                <code className="task-id">{t.id}</code>
                {t.epoch !== null && <span className="muted">epoch {t.epoch}</span>}
                <span className={`outcome ${t.outcome}`}>{outcomeName(t.outcome)}</span>
                <ChevronIcon />
              </summary>
              <TaskBody task={t} run={alone[keyOf(t)] ?? run} />
            </details>
          </li>
        ))}
      </ul>
      {tasks.length > FIRST_TASKS && (
        <button
          type="button"
          className="text-button task-rows-more"
          aria-expanded={all}
          onClick={() => {
            setAll(!all);
          }}
        >
          {all ? 'Show fewer' : `Show all ${formatCount(tasks.length)} tasks`}
        </button>
      )}
    </section>
  );
}

function TaskBody({ task, run }: { task: TaskOutcome; run: Loaded<RunTranscript> | null }) {
  if (run === null || run === 'loading')
    return (
      <p className="task-body muted" role="status">
        Reading the run&apos;s log…
      </p>
    );
  if (!run.ok)
    return (
      <div className="task-body">
        <Failure outcome={run} />
      </div>
    );
  const t = run.value.tasks.find((x) => sameTask(x, task));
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
          <Plain text={t.input} none="The log has no question." />
        </dd>
        <dt>Agent&apos;s answer</dt>
        <dd>
          <Plain text={t.answer} none="No answer." />
        </dd>
        <dt>Expected</dt>
        <dd>
          <Plain text={t.target} none="The log has no expected answer." />
        </dd>
        <dt>Grade</dt>
        <dd>
          <span className={`outcome ${t.outcome}`}>{outcomeName(t.outcome)}</span>
        </dd>
        {t.score?.explanation && (
          <>
            <dt>Grader&apos;s reason</dt>
            <dd>
              <Plain text={t.score.explanation} />
            </dd>
          </>
        )}
        {t.error && (
          <>
            <dt>Error</dt>
            <dd>
              <Plain text={t.error} />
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
      {t.steps.length > 0 && (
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
                {s.text && s.text.text.trim() !== '' && <Plain text={s.text} />}
                {s.toolCalls.map((c, j) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: the calls never change order.
                  <div key={j} className="tool-call">
                    <p className="log-step-who">
                      Calls <code>{c.name}</code>
                    </p>
                    {c.arguments && <Plain text={c.arguments} />}
                  </div>
                ))}
                {s.error && (
                  <div className="tool-error">
                    <p className="log-step-who">Failed</p>
                    <Plain text={s.error} />
                  </div>
                )}
              </li>
            ))}
          </ol>
          {t.stepsCut && (
            <p className="muted">
              The task had more messages than the app shows. The log has them all.
            </p>
          )}
        </details>
      )}
    </div>
  );
}

/** Text from the log, as it is: never markup, and links aren't made clickable. Long text scrolls in its box. */
function Plain({ text, none }: { text: LogText | null; none?: string }) {
  if (text === null || text.text.trim() === '') return <span className="muted">{none ?? ''}</span>;
  const pre = <pre className="plain log-text">{text.text}</pre>;
  return (
    <>
      {scrolls(text.text) ? (
        // A box that scrolls takes the keyboard's focus, so that it can be scrolled without a mouse.
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrolling region has to be reachable by keyboard.
        <section className="log-box" aria-label="Text from the log" tabIndex={0}>
          {pre}
        </section>
      ) : (
        <div className="log-box">{pre}</div>
      )}
      {text.cut && <p className="muted log-cut">Cut at 20,000 characters. The log has the rest.</p>}
    </>
  );
}
