import { useEffect, useState } from 'react';
import {
  type CatalogEntry,
  customerModelProblem,
  DEFAULT_TASKS,
  FIRST_LOOK,
  MAX_MODEL_NAME,
  MAX_TASKS,
  type TaskCount,
} from '../shared/api';
import type { RunChoice, SessionRun } from './App';
import { folderName, scoreText } from './format';
import { announcement, fractionDone, type Progress, progressText } from './progress';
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
  onStart: (evalId: string, agent: string, tasks: TaskCount, userModel: string | null) => void;
  loginDown: boolean;
  onCheck: () => void;
}

export function RunView(props: Props) {
  const { repo, agents, catalog, choice, onChoice, runs, running, onStart, loginDown, onCheck } =
    props;
  const [all, setAll] = useState(false);
  const [limit, setLimit] = useState(String(DEFAULT_TASKS));
  // What the person typed for each eval's customer; until then, the model the published results used.
  const [customers, setCustomers] = useState<Record<string, string>>({});

  const runnable = catalog.filter((e) => !e.cantRun);
  const titleOf = (id: string) => catalog.find((e) => e.id === id)?.title ?? id;
  const chosenEval = runnable.find((e) => e.id === choice.evalId) ?? null;
  const n = Number(limit);
  const limitOk = Number.isInteger(n) && n >= 1 && n <= MAX_TASKS;
  // An eval has a customer when the catalog names the model that played it in the published results.
  const hasCustomer = chosenEval?.publishedUserModel != null;
  const customer = chosenEval
    ? (customers[chosenEval.id] ?? chosenEval.publishedUserModel ?? '')
    : '';
  const customerProblem = hasCustomer ? customerModelProblem(customer.trim()) : null;
  const ready =
    repo !== null &&
    choice.agent !== null &&
    chosenEval !== null &&
    (all || limitOk) &&
    customerProblem === null &&
    !running &&
    !loginDown;

  return (
    <section className="view run-view">
      <div className="view-header">
        <h1 className="display">Run</h1>
      </div>

      <form
        className="card run-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready)
            onStart(
              chosenEval.id,
              choice.agent ?? '',
              all ? 'all' : n,
              hasCustomer ? customer.trim() : null,
            );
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

          {hasCustomer && chosenEval && (
            <>
              <label htmlFor="run-customer">Customer model</label>
              <div className="customer">
                <input
                  id="run-customer"
                  type="text"
                  value={customer}
                  maxLength={MAX_MODEL_NAME}
                  spellCheck={false}
                  autoComplete="off"
                  aria-describedby="run-customer-about"
                  aria-invalid={customerProblem !== null}
                  onChange={(e) => {
                    setCustomers((all) => ({ ...all, [chosenEval.id]: e.target.value }));
                  }}
                />
                <p
                  id="run-customer-about"
                  className={customerProblem ? 'cant-run small-text' : 'muted small-text'}
                >
                  {customerProblem ??
                    'A model plays the customer your agent talks to, on your API key for it. The published results used ' +
                      `${chosenEval.publishedUserModel ?? 'it'}.`}
                </p>
              </div>
            </>
          )}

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

      {running && <Running run={running} open={repo} title={titleOf(running.evalId)} />}

      {runs.some((r) => r.outcome !== null) && <h2 className="section-title">This session</h2>}
      <ul className="runs">
        {runs
          .filter((r) => r.outcome !== null)
          .map((r, i) => (
            <li key={r.id}>
              <details className="card run" open={i === 0}>
                <summary>
                  <RunHeading run={r} open={repo} title={titleOf(r.evalId)} />
                </summary>
                <RunBody run={r} entry={catalog.find((e) => e.id === r.evalId) ?? null} />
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

function Running({ run, open, title }: { run: SessionRun; open: string | null; title: string }) {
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
  const p = run.progress;

  return (
    <div className="card running">
      <div className="running-head">
        <div className="running-text">
          <p className="eyebrow">Running</p>
          <h2 className="display">{title}</h2>
          <p className="muted">
            on <span className="name">{run.agent}</span>
            {elsewhere(run, open)} ·{' '}
            {run.tasks === 'all' ? 'every task' : `${String(run.tasks)} tasks`} ·{' '}
            <span className="elapsed">{elapsed(now - run.startedAt)}</span>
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
      <RunProgressView progress={p} />
      <Announcer progress={p} />
      {p.tasks === null && <div className="indeterminate" aria-hidden="true" />}
    </div>
  );
}

function RunProgressView({ progress: p }: { progress: Progress }) {
  const share = fractionDone(p);
  if (p.tasks === null || share === null) {
    return (
      <p className="muted small-text running-starting">
        Starting. The eval loads its tasks first, which can take a minute.
      </p>
    );
  }
  const counts = [
    { name: 'correct', count: p.correct },
    { name: 'wrong', count: p.incorrect },
    ...(p.notAttempted === null ? [] : [{ name: 'not attempted', count: p.notAttempted }]),
    { name: 'failed', count: p.errors },
  ];
  return (
    <div className="progress">
      <p className="progress-done">
        <span className="number">{formatCount(p.done)}</span>
        <span className="muted">of {formatCount(p.tasks)} tasks done</span>
      </p>
      <div
        className="progress-track"
        role="progressbar"
        aria-label="Tasks done"
        aria-valuemin={0}
        aria-valuemax={p.tasks}
        aria-valuenow={p.done}
        aria-valuetext={`${formatCount(p.done)} of ${formatCount(p.tasks)} tasks done`}
      >
        <span className="progress-fill" style={{ width: `${String(share * 100)}%` }} />
      </div>
      <p className="breakdown progress-counts">
        {counts.map((c) => (
          <span key={c.name}>
            <span className="breakdown-count">{formatCount(c.count)}</span> {c.name}
          </span>
        ))}
      </p>
    </div>
  );
}

/** Tells a screen reader how the run is going, politely and only at each milestone. */
function Announcer({ progress }: { progress: Progress }) {
  const step = announcement(progress);
  const [said, setSaid] = useState({ step, text: progressText(progress) });
  if (step !== said.step) setSaid({ step, text: progressText(progress) });
  return (
    <p className="visually-hidden" role="status" aria-live="polite">
      {said.text}
    </p>
  );
}

function RunHeading({ run, open, title }: { run: SessionRun; open: string | null; title: string }) {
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
        <span className="name">{title}</span> <span className="muted">on</span>{' '}
        <span className="name">{run.agent}</span>
        {elsewhere(run, open)}
      </span>
      <span className="muted small-text">
        {summary} · {time}
      </span>
    </span>
  );
}

function RunBody({ run, entry }: { run: SessionRun; entry: CatalogEntry | null }) {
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
      <RunDetails result={o.value} entry={entry} />
    </>
  );
}
