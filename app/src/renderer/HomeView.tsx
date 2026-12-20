import { useEffect, useRef, useState } from 'react';
import { type CatalogEntry, FIRST_LOOK, type Outcome, type RunResult } from '../shared/api';
import type { Section } from './App';
import {
  change,
  dateTime,
  folderName,
  likelyText,
  percent,
  scoreText,
  share,
  shortDate,
} from './format';
import { PublishedList } from './PublishedScores';
import { bestFirst } from './published';
import { RangeBar } from './RangeBar';
import { RunDetails } from './RunDetails';
import { Failure, Loading } from './ui';

interface Props {
  repo: string | null;
  results: Outcome<RunResult[]> | null;
  agents: string[];
  catalog: CatalogEntry[];
  onReload: () => void;
  onChoose: () => void;
  onSection: (section: Section) => void;
  onRun: (agent: string) => void;
}

interface Pick {
  agent: string;
  evalId: string;
}

const key = (agent: string, evalId: string): string => JSON.stringify([agent, evalId]);

/** The results overview: a scorecard for each agent, or the three steps to a first run. */
export function HomeView(props: Props) {
  const { repo, results, agents, catalog, onReload } = props;
  const [picked, setPicked] = useState<Pick | null>(null);
  const [active, setActive] = useState<number | null>(null);
  const historyRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!picked) return;
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    historyRef.current?.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'start' });
  }, [picked]);

  if (!repo) {
    return (
      <section className="view textured">
        <Steps {...props} />
      </section>
    );
  }

  const header = (
    <div className="view-header">
      <div>
        <h1 className="display">Overview</h1>
        <p className="muted" title={repo}>
          {folderName(repo)}
        </p>
      </div>
      <button type="button" onClick={onReload} disabled={results === null}>
        Refresh
      </button>
    </div>
  );

  if (results === null) {
    return (
      <section className="view">
        {header}
        <Loading>Reading the runs in this repository…</Loading>
      </section>
    );
  }
  if (!results.ok) {
    return (
      <section className="view">
        {header}
        <Failure outcome={results} />
      </section>
    );
  }
  if (results.value.length === 0) {
    return (
      <section className="view textured">
        <Steps {...props} />
      </section>
    );
  }

  const runs = results.value;
  // Newest first, as the engine lists them.
  const byPair = new Map<string, RunResult[]>();
  for (const r of runs) {
    const k = key(r.agent, r.evalId);
    byPair.set(k, [...(byPair.get(k) ?? []), r]);
  }
  const unsaved = [...new Set(runs.map((r) => r.agent))].filter((a) => !agents.includes(a));
  const ran = new Set(runs.map((r) => r.evalId));
  const evals = [
    ...catalog.filter((e) => ran.has(e.id)).map((e) => ({ id: e.id, title: e.title })),
    ...[...ran].filter((id) => !catalog.some((e) => e.id === id)).map((id) => ({ id, title: id })),
  ];
  const titleOf = (id: string) => evals.find((e) => e.id === id)?.title ?? id;
  const history = picked ? (byPair.get(key(picked.agent, picked.evalId)) ?? []) : [];
  const entry = picked ? (catalog.find((e) => e.id === picked.evalId) ?? null) : null;
  const published = bestFirst(entry?.published ?? []);

  return (
    <section className="view textured">
      {header}
      <p className="muted small-text lede">
        The newest run of each eval on each agent. The bar is the whole eval: the band is where the
        score likely is, the mark is what this run scored. Choose a row to see every run.
      </p>
      <div className="scorecards">
        {[...agents, ...unsaved].map((agent) => {
          const rows = evals.filter((e) => byPair.has(key(agent, e.id)));
          return (
            <article key={agent} className="card scorecard">
              <header className="scorecard-head">
                <h2 className="display">{agent}</h2>
                {unsaved.includes(agent) && <span className="chip">not in gg-eval.yaml</span>}
              </header>
              {rows.length === 0 ? (
                <div className="scorecard-empty">
                  <p className="muted">No runs yet.</p>
                  <button
                    type="button"
                    className="small"
                    onClick={() => {
                      props.onRun(agent);
                    }}
                  >
                    Run an eval
                  </button>
                </div>
              ) : (
                <ul className="score-rows">
                  {rows.map((e) => {
                    const [newest, before] = byPair.get(key(agent, e.id)) ?? [];
                    if (!newest) return null;
                    const isPicked = picked?.agent === agent && picked.evalId === e.id;
                    return (
                      <li key={e.id}>
                        <button
                          type="button"
                          className={`score-row${isPicked ? ' picked' : ''}`}
                          aria-pressed={isPicked}
                          onClick={() => {
                            setPicked(isPicked ? null : { agent, evalId: e.id });
                            setActive(null);
                          }}
                        >
                          <ScoreLine title={e.title} result={newest} before={before} />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </article>
          );
        })}
      </div>

      {picked && history.length > 0 && (
        <section className="history" aria-label="Every run" ref={historyRef}>
          <h2 className="display">
            {titleOf(picked.evalId)} <span className="muted">on</span> {picked.agent}
          </h2>
          <ol className="runs">
            {history.map((r, i) => {
              const older = history[i + 1];
              const diff = older ? change(r, older) : null;
              return (
                <li key={r.log}>
                  <details className="card run" open={i === 0}>
                    <summary>
                      <span className="run-summary">
                        <span className="run-score">{scoreText(r)}</span>
                        <RangeBar result={r} before={older} published={published} active={active} />
                        <span className="muted small-text run-when">{dateTime(r.when)}</span>
                      </span>
                      <span className="muted small-text run-change">
                        {r.likely ? likelyText(r.likely) : 'nothing graded'}
                        {diff && ` · ${diff}`}
                        {r.graded < FIRST_LOOK && ' · first look'}
                      </span>
                    </summary>
                    <RunDetails result={r} hero={false} entry={entry} />
                  </details>
                </li>
              );
            })}
          </ol>
          <PublishedList
            scores={published}
            note={entry?.publishedNote ?? null}
            active={active}
            onActive={setActive}
          />
        </section>
      )}
    </section>
  );
}

/** The newest score large, its range bar with the run before behind it, the date and the change. */
function ScoreLine({
  title,
  result,
  before,
}: {
  title: string;
  result: RunResult;
  before?: RunResult;
}) {
  const scored = share(result);
  const diff = before ? change(result, before) : null;
  return (
    <>
      <span className="score-top">
        <span className="score-eval">{title}</span>
        <span className="muted small-text">{shortDate(result.when)}</span>
      </span>
      <span className="score-mid">
        <span className="number">{scored === null ? '—' : percent(scored)}</span>
        <span className="muted small-text">{scoreText(result)}</span>
        <span className="score-note">
          {result.graded < FIRST_LOOK && <span className="chip">first look</span>}
          {diff && <span className="muted small-text">{diff}</span>}
        </span>
      </span>
      <RangeBar result={result} before={before} />
    </>
  );
}

/** Before the first run: the three steps, each with the one thing to do. */
function Steps({ repo, agents, onChoose, onSection }: Props) {
  const steps = [
    {
      title: 'Add your agents',
      text: 'gg-eval looks through your repository for agents it can run. Save the ones you want.',
      done: agents.length > 0,
      action: repo ? 'Find agents' : 'Choose folder…',
      go: () => {
        if (repo) onSection('agents');
        else onChoose();
      },
    },
    {
      title: 'Pick an eval',
      text: 'Each eval in the catalog is published, with an open license. Suggest finds the ones that fit.',
      done: false,
      action: 'See the evals',
      go: () => {
        onSection('evals');
      },
    },
    {
      title: 'Run it',
      text: 'Start with a few tasks for a first look. The score shows here, with how far to trust it.',
      done: false,
      action: 'Run an eval',
      go: () => {
        onSection('run');
      },
    },
  ];
  const next = steps.findIndex((s) => !s.done);
  return (
    <div className="steps-wrap">
      <h1 className="display hero-title">How good is your agent, really?</h1>
      <p className="muted lede">
        {repo
          ? `No runs in ${folderName(repo)} yet. Three steps to the first score.`
          : 'Choose your repository to begin. gg-eval only reads its files.'}
      </p>
      <ol className="steps">
        {steps.map((s, i) => (
          <li key={s.title} className={`card step${s.done ? ' done' : ''}`}>
            <span className="step-number" aria-hidden="true">
              {s.done ? '✓' : i + 1}
            </span>
            <h2 className="display">{s.title}</h2>
            <p className="muted">{s.text}</p>
            <button
              type="button"
              className={i === next ? 'primary' : ''}
              disabled={i > 0 && !repo}
              onClick={s.go}
            >
              {s.action}
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}
