import { useEffect, useState } from 'react';
import {
  type CatalogEntry,
  DEFAULT_TASKS,
  FIRST_LOOK,
  MAX_TASKS,
  type TaskCount,
} from '../shared/api';
import type { RunChoice, SessionRun } from './App';
import { folderName, scoreText } from './format';
import { RunDetails } from './RunDetails';
import { api, Failure, formatCount, LoginDown, Message } from './ui';

interface Props {
  repo: string | null;
  agents: string[];
  catalog: CatalogEntry[];
  choice: RunChoice;
  onChoice: (next: Partial<RunChoice>) => void;
  runs: SessionRun[];
  running: SessionRun | null;
  onStart: (evalId: string, agent: string, tasks: TaskCount) => void;
  loginDown: boolean;
  onCheck: () => void;
}

export function RunView(props: Props) {
  const { repo, agents, catalog, choice, onChoice, runs, running, onStart, loginDown, onCheck } =
    props;
  const [all, setAll] = useState(false);
  const [limit, setLimit] = useState(String(DEFAULT_TASKS));

  const runnable = catalog.filter((e) => !e.cantRun);
  const chosenEval = runnable.find((e) => e.id === choice.evalId) ?? null;
  const n = Number(limit);
  const limitOk = Number.isInteger(n) && n >= 1 && n <= MAX_TASKS;
  const ready =
    repo !== null &&
    choice.agent !== null &&
    chosenEval !== null &&
    (all || limitOk) &&
    !running &&
    !loginDown;

  return (
    <section className="view">
      <div className="view-header">
        <h1>Run</h1>
      </div>

      <form
        className="panel run-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) onStart(chosenEval.id, choice.agent ?? '', all ? 'all' : n);
        }}
      >
        <div className="form-grid">
          <label htmlFor="run-agent">Agent</label>
          <select
            id="run-agent"
            value={choice.agent ?? ''}
            onChange={(e) => {
              onChoice({ agent: e.target.value });
            }}
            disabled={agents.length === 0}
          >
            <option value="" disabled>
              {agents.length === 0 ? 'Save an agent in Agents first' : 'Choose an agent'}
            </option>
            {agents.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>

          <label htmlFor="run-eval">Eval</label>
          <select
            id="run-eval"
            value={chosenEval?.id ?? ''}
            onChange={(e) => {
              onChoice({ evalId: e.target.value });
            }}
            disabled={runnable.length === 0}
          >
            <option value="" disabled>
              Choose an eval
            </option>
            {runnable.map((e) => (
              <option key={e.id} value={e.id}>
                {e.title}
              </option>
            ))}
          </select>

          <span className="label">Tasks</span>
          <div className="tasks">
            <label className="inline">
              <input
                type="radio"
                name="tasks"
                checked={!all}
                onChange={() => {
                  setAll(false);
                }}
              />
              The first
              <input
                type="number"
                min={1}
                max={MAX_TASKS}
                step={1}
                value={limit}
                aria-label="How many tasks"
                className="limit"
                onFocus={() => {
                  setAll(false);
                }}
                onChange={(e) => {
                  setLimit(e.target.value);
                }}
              />
            </label>
            <label className="inline">
              <input
                type="radio"
                name="tasks"
                checked={all}
                onChange={() => {
                  setAll(true);
                }}
              />
              All {chosenEval ? formatCount(chosenEval.tasks) : ''}
            </label>
          </div>
        </div>
        {!all && !limitOk && <p className="cant-run">Enter a whole number of 1 or more.</p>}
        {all && chosenEval && chosenEval.tasks > FIRST_LOOK && (
          <p className="muted small-text">
            Every task can take hours and many tokens. A run of a few tasks shows about how many the
            whole eval would take.
          </p>
        )}
        <div className="form-actions">
          <button type="submit" className="primary" disabled={!ready}>
            Start
          </button>
          {loginDown && <LoginDown action="Running an eval" onCheck={onCheck} />}
        </div>
      </form>

      {running && <Running run={running} open={repo} />}

      {runs.some((r) => r.outcome !== null) && <h2>This session</h2>}
      <ul className="results">
        {runs
          .filter((r) => r.outcome !== null)
          .map((r, i) => (
            <li key={r.id}>
              <details className="result" open={i === 0}>
                <summary>
                  <RunHeading run={r} open={repo} />
                </summary>
                <RunBody run={r} />
              </details>
            </li>
          ))}
      </ul>
    </section>
  );
}

function elapsed(ms: number): string {
  const s = Math.floor(ms / 1000);
  const m = Math.floor(s / 60);
  return m > 0 ? `${String(m)} min ${String(s % 60)} s` : `${String(s)} s`;
}

/** " in other-repo", for a run in a repository other than the open one. */
function elsewhere(run: SessionRun, open: string | null) {
  if (run.repo === open) return null;
  return (
    <>
      {' '}
      in{' '}
      <span className="name" title={run.repo}>
        {folderName(run.repo)}
      </span>
    </>
  );
}

function Running({ run, open }: { run: SessionRun; open: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  const [stopping, setStopping] = useState(false);
  useEffect(() => {
    const t = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(t);
    };
  }, []);

  return (
    <div className="panel running" role="status">
      <div>
        <p className="row-title">
          <span className="spinner" aria-hidden="true" />
          Running <span className="name">{run.evalId}</span> on{' '}
          <span className="name">{run.agent}</span>
          {elsewhere(run, open)}
        </p>
        <p className="muted small-text">
          {run.tasks === 'all' ? 'Every task' : `${String(run.tasks)} tasks`} ·{' '}
          {elapsed(now - run.startedAt)}. A run can take many minutes.
        </p>
      </div>
      <button
        type="button"
        disabled={stopping}
        onClick={() => {
          setStopping(true);
          void api.cancelRun();
        }}
      >
        {stopping ? 'Stopping…' : 'Cancel'}
      </button>
    </div>
  );
}

function RunHeading({ run, open }: { run: SessionRun; open: string | null }) {
  const o = run.outcome;
  const time = new Date(run.startedAt).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  });
  let summary = '';
  if (o?.ok) {
    summary = scoreText(o.value);
  } else if (o) {
    summary = o.reason === 'cancelled' ? 'Stopped' : 'Failed';
  }
  return (
    <span className="result-heading">
      <span>
        <span className="name">{run.evalId}</span> on <span className="name">{run.agent}</span>
        {elsewhere(run, open)}
      </span>
      <span className="muted">
        {summary} · {time}
      </span>
    </span>
  );
}

function RunBody({ run }: { run: SessionRun }) {
  const o = run.outcome;
  if (!o) return null;
  if (!o.ok) return <Failure outcome={o} />;
  return (
    <>
      {o.warning && (
        <Message tone="warning">
          <pre className="plain">{o.warning}</pre>
        </Message>
      )}
      <RunDetails result={o.value} />
    </>
  );
}
