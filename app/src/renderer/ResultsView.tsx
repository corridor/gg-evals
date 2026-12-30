import { useState } from 'react';
import { type CatalogEntry, FIRST_LOOK, type Outcome, type RunResult } from '../shared/api';
import type { Section } from './App';
import { CompareView } from './CompareView';
import { folderName, percent, percentText, scoreText, share, shortDate } from './format';
import { HistoryChart } from './HistoryChart';
import {
  aboutTheSame,
  attackNamesText,
  changeText,
  compareFrom,
  modelsText,
  movedText,
  noScoreShort,
  noScoreText,
  onModelName,
  type Pair,
  pairKey,
  pairsOf,
  stillThere,
} from './history';
import { CheckIcon, CompareIcon, KindIcon } from './icons';
import { OtherModelNote } from './OtherModel';
import { PairRow } from './PairRow';
import { Picker } from './Picker';
import { comparable, publishedCount } from './published';
import { RangeBar } from './RangeBar';
import { BackButton, Failure, Loading } from './ui';

/** Where the Results screen is: the list, one agent's history on one eval, or two runs side by side. */
export type ResultsPlace =
  | { at: 'list' }
  | { at: 'pair'; agent: string; evalId: string; onModel?: string | null }
  | { at: 'compare'; a: string; b: string; back: ResultsPlace };

interface Props {
  repo: string | null;
  results: Outcome<RunResult[]> | null;
  /** Saved agents, in gg-eval.yaml's order. */
  agents: string[];
  catalog: CatalogEntry[];
  place: ResultsPlace;
  onPlace: (place: ResultsPlace) => void;
  onReload: () => void;
  onChoose: () => void;
  onSection: (section: Section) => void;
  /** To the Run screen with these filled in. */
  onCompose: (agent: string, evalId: string | null, onModel: string | null) => void;
  /** Opens a run on the Run screen. */
  onOpenRun: (log: string) => void;
}

export function ResultsView(props: Props) {
  const { repo, results, catalog, place } = props;
  if (!repo) {
    return (
      <section className="view">
        <Steps {...props} />
      </section>
    );
  }
  if (results === null || !results.ok || results.value.length === 0) {
    return (
      <section className="view">
        {results?.ok ? (
          <Steps {...props} />
        ) : (
          <>
            <Head {...props} />
            {results === null ? (
              <Loading>Reading the runs in this repository…</Loading>
            ) : (
              !results.ok && <Failure outcome={results} />
            )}
          </>
        )}
      </section>
    );
  }

  const runs = results.value;
  const titleOf = (id: string) => catalog.find((e) => e.id === id)?.title ?? id;
  if (place.at === 'compare') {
    const a = runs.find((r) => r.log === place.a);
    const b = runs.find((r) => r.log === place.b);
    if (a && b) {
      return (
        <CompareView
          a={a}
          b={b}
          runs={runs}
          entry={catalog.find((e) => e.id === a.evalId) ?? null}
          onPick={(next) => {
            props.onPlace({ ...place, ...next });
          }}
          onBack={() => {
            props.onPlace(place.back);
          }}
          backLabel={place.back.at === 'pair' ? 'Every run' : 'All results'}
          onOpenRun={props.onOpenRun}
        />
      );
    }
  }
  const pairs = pairsOf(runs);
  if (place.at === 'pair') {
    const key = pairKey(place.agent, place.evalId, place.onModel);
    const pair = pairs.find((p) => pairKey(p.agent, p.evalId, p.onModel) === key);
    if (pair) {
      return (
        <PairHistory
          {...props}
          pair={pair}
          others={pairs.filter((p) => p.evalId === pair.evalId && p !== pair)}
          title={titleOf(pair.evalId)}
          entry={catalog.find((e) => e.id === pair.evalId) ?? null}
        />
      );
    }
  }
  return <ResultsList {...props} pairs={pairs} runs={runs} titleOf={titleOf} />;
}

function Head({ repo, results, onReload }: Props) {
  const count = results?.ok ? results.value.length : 0;
  return (
    <header className="page-head">
      <div>
        <h1 className="title">Results</h1>
        <p>
          {repo ? folderName(repo) : ''}
          {count > 0 && `, ${String(count)} ${count === 1 ? 'run' : 'runs'}`}
        </p>
      </div>
      <button type="button" className="pill" onClick={onReload} disabled={results === null}>
        Read again
      </button>
    </header>
  );
}

/** One group for each eval that has run, a row for each agent that ran it. */
function ResultsList(
  props: Props & { pairs: Pair[]; runs: RunResult[]; titleOf: (id: string) => string },
) {
  const { pairs, catalog, agents, titleOf } = props;
  const ran = [...new Set(pairs.map((p) => p.evalId))];
  const order = [
    ...catalog.filter((e) => ran.includes(e.id)).map((e) => e.id),
    ...ran.filter((id) => !catalog.some((e) => e.id === id)),
  ];
  return (
    <section className="view results-view">
      <Head {...props} />
      <p className="page-lede">
        The newest run of each agent on each eval. The bar is the whole eval from 0 to 100%: the
        band is where its score likely is, the ticks under it are others&apos; published scores.
      </p>
      {order.map((evalId) => {
        const entry = catalog.find((e) => e.id === evalId) ?? null;
        const published = comparable(entry);
        const rows = pairs
          .filter((p) => p.evalId === evalId)
          // An agent's own model before any other that it was put on.
          .sort(
            (x, y) =>
              rank(agents, x.agent) - rank(agents, y.agent) ||
              Number(x.onModel !== null) - Number(y.onModel !== null),
          );
        return (
          <section key={evalId} className="result-group" aria-label={titleOf(evalId)}>
            <h2 className="result-group-title">
              {entry && <KindIcon kind={entry.kind} />}
              {titleOf(evalId)}
              <span className="muted">{publishedCount(entry)}</span>
            </h2>
            <ul className="sheet pair-rows">
              {rows.map((p) => (
                <li key={pairKey(p.agent, p.evalId, p.onModel)}>
                  <PairRow
                    pair={p}
                    name={p.agent}
                    tag={agents.includes(p.agent) ? null : 'not saved'}
                    published={published}
                    onOpen={() => {
                      props.onPlace({ ...p, at: 'pair' });
                    }}
                  />
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </section>
  );
}

const rank = (agents: string[], name: string): number => {
  const i = agents.indexOf(name);
  return i === -1 ? agents.length : i;
};

/** Every run of one agent on one eval: a chart over time, then the runs newest first, two of which can be compared. */
function PairHistory(
  props: Props & {
    pair: Pair;
    others: Pair[];
    title: string;
    entry: CatalogEntry | null;
  },
) {
  const { pair, others, title, entry, onPlace } = props;
  // By log, and only those still in the list after it is read again.
  const [checked, setPicked] = useState<string[]>([]);
  const picked = stillThere(checked, pair.runs);
  const published = comparable(entry);
  const names = attackNamesText(pair.runs);
  const models = modelsText(pair.runs);
  const [newest] = pair.runs;
  if (!newest) return null;
  const scored = share(newest);
  const { agent, evalId, onModel } = pair;
  const here: ResultsPlace = { at: 'pair', agent, evalId, onModel };
  const compare = (a: string, b: string) => {
    onPlace({ at: 'compare', a, b, back: here });
  };
  const toggle = (log: string) => {
    setPicked(picked.includes(log) ? picked.filter((l) => l !== log) : [...picked, log].slice(-2));
  };

  return (
    <section className="view run-view">
      <BackButton
        label="All results"
        onBack={() => {
          onPlace({ at: 'list' });
        }}
      />
      <h1 className="question">
        <span className="question-line">
          <span>How has</span>{' '}
          <span className="blank filled fixed">
            <span className="picker-label">{pair.agent}</span>
          </span>{' '}
          <span>done</span>
        </span>{' '}
        <span className="question-line">
          <span>on</span>{' '}
          <span className="blank filled fixed">
            <span className="picker-label">{title}</span>
          </span>
          <span className="question-end">?</span>
        </span>
      </h1>

      <article className="sheet history-card">
        <div className="history-top">
          <p className="count">
            {scored === null ? (
              <span className="number none">No score</span>
            ) : (
              <span className="number">{percent(scored)}</span>
            )}
            <span className="count-of">
              {scored === null ? 'the newest run' : `newest, ${scoreText(newest)}`}
            </span>
          </p>
          <p className="history-say">
            {scored === null
              ? noScoreText(newest)
              : pair.runs[1]
                ? sayChange(newest, pair.runs[1])
                : 'The first run. Run it again to see whether it moves.'}
          </p>
        </div>
        <OtherModelNote result={newest} />
        {names && <p className="history-caution">{names}</p>}
        {models && <p className="history-caution">{models}</p>}
        <HistoryChart runs={pair.runs} published={published} picked={picked} />

        <h2 className="history-list-title">
          Every run, newest first
          <span className="muted">choose two to compare</span>
        </h2>
        <ol className="history-runs-list">
          {pair.runs.map((r, i) => {
            const s = share(r);
            const older = pair.runs[i + 1];
            const moved = older ? changeText(r, older) : null;
            const isPicked = picked.includes(r.log);
            return (
              <li key={r.log} className={isPicked ? 'picked' : undefined}>
                <label className="history-pick">
                  <input
                    type="checkbox"
                    className="visually-hidden"
                    checked={isPicked}
                    onChange={() => {
                      toggle(r.log);
                    }}
                  />
                  <span className="check-box" aria-hidden="true">
                    {isPicked && <CheckIcon />}
                  </span>
                  <span className="history-when">{shortDate(r.when)}</span>
                  <span className="history-score">{s === null ? 'no score' : percent(s)}</span>
                  <span className="history-bar">
                    <RangeBar result={r} published={published} still />
                  </span>
                  <span className="history-note">
                    {s === null ? noScoreShort(r) : scoreText(r)}
                    {moved && `, ${moved}`}
                    {s !== null && r.graded < FIRST_LOOK && (
                      <span className="chip">first look</span>
                    )}
                  </span>
                </label>
                <button
                  type="button"
                  className="pill quiet"
                  onClick={() => {
                    props.onOpenRun(r.log);
                  }}
                >
                  Open
                </button>
              </li>
            );
          })}
        </ol>

        <footer className="sheet-foot">
          <button
            type="button"
            className="go"
            disabled={picked.length !== 2}
            onClick={() => {
              const [a, b] = picked;
              if (a && b) compare(a, b);
            }}
          >
            <CompareIcon />
            {picked.length === 2
              ? 'Compare these two'
              : picked.length === 1
                ? 'Choose one more to compare'
                : 'Choose two runs to compare'}
          </button>
          {others.length > 0 && (
            <Picker
              name="Compare with another"
              label="Compare with another"
              items={others.map((o) => {
                const top = o.runs[0];
                return {
                  value: top?.log ?? o.agent,
                  label: o.onModel
                    ? onModelName(
                        o.agent,
                        o.onModel,
                        [pair, ...others].map((p) => p.onModel),
                      )
                    : o.agent,
                  hint: top ? `${percentText(top)}, ${shortDate(top.when)}` : undefined,
                };
              })}
              selected={null}
              onPick={(log) => {
                compare(compareFrom(picked, newest.log), log);
              }}
            />
          )}
          {/* Only an agent still saved can run: the composer would put another in its place. */}
          {props.agents.includes(pair.agent) && (
            <button
              type="button"
              className="pill push-right"
              onClick={() => {
                props.onCompose(agent, evalId, onModel);
              }}
            >
              Run it again
            </button>
          )}
        </footer>
      </article>
    </section>
  );
}

const sayChange = (newest: RunResult, before: RunResult): string => {
  const moved = changeText(newest, before);
  if (moved === null) return 'The run before has no score to compare with.';
  const start = `${moved.charAt(0).toUpperCase()}${moved.slice(1)}`;
  return aboutTheSame(newest, before) && !attackNamesText([newest, before])
    ? `About the same: ${moved}. ${movedText(newest, before)}`
    : `${start}. ${movedText(newest, before)}`;
};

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
      <h1 className="title hero-title">How good is your agent, really?</h1>
      <p className="page-lede">
        {repo
          ? `No runs in ${folderName(repo)} yet. Three steps to the first score.`
          : 'Choose your repository to begin. gg-eval only reads its files.'}
      </p>
      <ol className="steps">
        {steps.map((s, i) => (
          <li key={s.title} className={`sheet step${s.done ? ' done' : ''}`}>
            <span className="step-number" aria-hidden="true">
              {s.done ? <CheckIcon /> : i + 1}
            </span>
            <h2>{s.title}</h2>
            <p>{s.text}</p>
            <button
              type="button"
              className={i === next ? 'go' : 'pill'}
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
