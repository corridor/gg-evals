import { type CSSProperties, type ReactNode, useState } from 'react';
import { type CatalogEntry, type RunResult, sameModel } from '../shared/api';
import { otherModelOf, otherModelText } from '../shared/other-model';
import {
  attackShare,
  dateTime,
  failedAttacksText,
  likelyText,
  modelOf,
  modelsOf,
  percent,
  rangeLabel,
  rangeText,
  scoreText,
  share,
  shortDate,
  tokensText,
  withModel,
} from './format';
import { sameGrader } from './grader';
import { HowItWorks } from './HowItWorks';
import {
  agentsDiffer,
  attackComparisonText,
  attackNamesText,
  compareTasks,
  comparisonText,
  endText,
  namesOf,
  noScoreShort,
  onModelName,
  overlaps,
  sharedText,
} from './history';
import { Picker } from './Picker';
import { at, band, comparable, dotAt, publishedText } from './published';
import { Asks, TaskId, useQuestions } from './RunTasks';
import { keyOf } from './transcript';
import { BackButton, formatCount, Whole } from './ui';

interface Props {
  a: RunResult;
  b: RunResult;
  /** Every run in the repository, to switch either side to another run of the same eval. */
  runs: RunResult[];
  entry: CatalogEntry | null;
  onPick: (next: { a?: string; b?: string }) => void;
  onBack: () => void;
  backLabel: string;
  onOpenRun: (log: string) => void;
  /** The repository the runs are in, for reading their tasks' questions. */
  repo: string;
}

/**
 * Two runs of one eval side by side: their ranges on one line, what the overlap means in a sentence, the tasks both ran
 * set side by side, and their facts in two columns.
 */
export function CompareView({
  a,
  b,
  runs,
  entry,
  onPick,
  onBack,
  backLabel,
  onOpenRun,
  repo,
}: Props) {
  const [na, nb] = namesOf(a, b, runs);
  const sameAgent = a.agent === b.agent;
  const choices = runs.filter((r) => r.evalId === a.evalId);
  const title = entry?.title ?? a.evalId;
  const attacks = attackComparisonText(a, b, runs);
  const names = attackNamesText([a, b]);
  const pick = (side: 'a' | 'b', run: RunResult, other: RunResult) => (
    <Picker
      name={side === 'a' ? 'First run' : 'Second run'}
      label={sameAgent ? shortDate(run.when) : run.agent}
      className={`blank filled${side === 'b' ? ' other' : ''}`}
      items={choices
        .filter((r) => r.log !== other.log)
        .map((r) => {
          const s = share(r);
          return {
            value: r.log,
            label: `${r.otherModel ? onModelName(r.agent, r.otherModel.model, choices.map(otherModelOf)) : withModel(r.agent, modelOf(r))}, ${shortDate(r.when)}`,
            hint: s === null ? noScoreShort(r) : `${percent(s)}, ${scoreText(r)}`,
          };
        })}
      selected={run.log}
      searchable={choices.length > 8}
      onPick={(log) => {
        onPick({ [side]: log });
      }}
    />
  );

  return (
    <section className="view run-view compare-view">
      <BackButton label={backLabel} onBack={onBack} />
      <h1 className="question">
        <span className="question-line">
          {pick('a', a, b)} <span className="question-word">against</span> {pick('b', b, a)}
        </span>{' '}
        <span className="question-line">
          <span className="question-plain">
            {sameAgent ? `${a.agent} on ${title}` : `on ${title}`}
          </span>
        </span>
      </h1>

      <article className="sheet compare-card">
        <p className="compare-say">{comparisonText(a, b, runs)}</p>
        {attacks && <p className="compare-say">{attacks}</p>}
        {names && <p className="compare-note">{names}</p>}
        {[a, b].map(
          (r) =>
            r.otherModel && (
              <p key={r.log} className="compare-note">
                {!sameAgent && `${r.agent}: `}
                {otherModelText(r.otherModel)}
              </p>
            ),
        )}
        <Lanes a={a} b={b} names={[na, nb]} entry={entry} />
        <TaskByTask
          key={`${a.log} ${b.log}`}
          a={a}
          b={b}
          names={[na, nb]}
          repo={repo}
          questions={entry?.kind === 'question'}
        />

        <dl className="compare-facts">
          <Fact name="" a={<Who run={a} name={na} />} b={<Who run={b} name={nb} side="b" />} />
          <Fact name="Agent model" a={<Model run={a} />} b={<Model run={b} />} />
          <Fact name="Score" a={scoreOf(a)} b={scoreOf(b)} />
          <Fact
            name="Likely on the whole eval"
            a={a.likely ? likelyText(a.likely).replace('likely ', '') : '—'}
            b={b.likely ? likelyText(b.likely).replace('likely ', '') : '—'}
          />
          {(a.attacks || b.attacks) && (
            <>
              <Fact name="Attacks that worked, lower is better" a={attacksOf(a)} b={attacksOf(b)} />
              <Fact
                name="The attack called it"
                a={a.attacks?.name ?? 'not recorded'}
                b={b.attacks?.name ?? 'not recorded'}
              />
            </>
          )}
          <Fact name="Tasks graded" a={formatCount(a.graded)} b={formatCount(b.graded)} />
          <Fact name="Tasks failed" a={failedOf(a)} b={failedOf(b)} />
          <Fact name="Tokens" a={tokensText(a)} b={tokensText(b)} />
          {(a.userModel || b.userModel) && (
            <Fact
              name="Customer model"
              a={<Name of={a.userModel ?? 'none'} />}
              b={<Name of={b.userModel ?? 'none'} />}
            />
          )}
          <Fact
            name="Grading"
            a={a.grader ? <Name of={a.grader} /> : 'by the eval itself'}
            b={b.grader ? <Name of={b.grader} /> : 'by the eval itself'}
          />
          <Fact name="Started" a={dateTime(a.when)} b={dateTime(b.when)} />
        </dl>
        {!sameGrader(a.grader, b.grader) && (
          <p className="compare-note">
            The two were graded by different models, which can move a score by itself.
          </p>
        )}
        {a.agent === b.agent && agentsDiffer(a, b) && (
          <p className="compare-note">
            The agent ran on {modelsOf(a).join(', ')} in one and {modelsOf(b).join(', ')} in the
            other.
          </p>
        )}
        {!sameModel(a.userModel ?? '', b.userModel ?? '') && (
          <p className="compare-note">
            Different models played the customer, which can move a score by itself.
          </p>
        )}

        <footer className="sheet-foot">
          <button
            type="button"
            className="pill"
            onClick={() => {
              onOpenRun(a.log);
            }}
          >
            Open {na}
          </button>
          <button
            type="button"
            className="pill"
            onClick={() => {
              onOpenRun(b.log);
            }}
          >
            Open {nb}
          </button>
        </footer>
      </article>
    </section>
  );
}

const Name = ({ of }: { of: string }) => (
  <code>
    <Whole>{of}</Whole>
  </code>
);

const Model = ({ run }: { run: RunResult }) => {
  const names = modelsOf(run).join(', ');
  return names === '' ? 'not known' : <Name of={names} />;
};

const scoreOf = (r: RunResult): ReactNode => {
  const s = share(r);
  return s === null ? (
    <span className="compare-none">no score, {noScoreShort(r)}</span>
  ) : (
    <>
      <span className="compare-percent number">{percent(s)}</span> {scoreText(r)}
    </>
  );
};

const failedOf = (r: RunResult): string =>
  [formatCount(r.errors.length), failedAttacksText(r.errors.length, r.attacks?.failed)]
    .filter(Boolean)
    .join('. ');

const attacksOf = (r: RunResult): ReactNode => {
  const s = attackShare(r);
  if (s === null || !r.attacks?.likely) return '—';
  return `${percent(s)}, ${formatCount(r.attacks.worked)} of ${formatCount(r.graded)}, ${likelyText(r.attacks.likely)}`;
};

function Who({ run, name, side = 'a' }: { run: RunResult; name: string; side?: 'a' | 'b' }) {
  return (
    <span className={`compare-who ${side}`}>
      <span className="compare-swatch" aria-hidden="true" />
      {name} <span className="muted">{run.agent === name ? shortDate(run.when) : run.agent}</span>
    </span>
  );
}

// Past this many, the rest wait for a click, so a full run's list doesn't stretch the page.
const FIRST_DIFFERENCES = 40;

/** The tasks both runs ran, matched by id: how many each got right, and each task where they ended differently. */
function TaskByTask({
  a,
  b,
  names,
  repo,
  questions,
}: {
  a: RunResult;
  b: RunResult;
  names: [string, string];
  repo: string;
  questions: boolean;
}) {
  const [all, setAll] = useState(false);
  const c = compareTasks(a, b);
  const read = useQuestions(repo, a, questions);
  const [na, nb] = names;
  const shown = c ? (all ? c.differ : c.differ.slice(0, FIRST_DIFFERENCES)) : [];
  return (
    <section className="task-compare" aria-labelledby="task-compare-title">
      <h2 id="task-compare-title" className="compare-section">
        Task by task
      </h2>
      <p className="compare-shared">{sharedText(a, b, names)}</p>
      {c && c.shared > 0 && (
        <>
          <dl className="task-counts">
            <div>
              <dt>Both right</dt>
              <dd className="number">{formatCount(c.bothRight)}</dd>
            </div>
            <div className="a">
              <dt>Only {na} right</dt>
              <dd className="number">{formatCount(c.onlyA)}</dd>
            </div>
            <div className="b">
              <dt>Only {nb} right</dt>
              <dd className="number">{formatCount(c.onlyB)}</dd>
            </div>
            <div>
              <dt>Neither right</dt>
              <dd className="number">{formatCount(c.neither)}</dd>
            </div>
          </dl>
          {c.differ.length === 0 ? (
            <p className="compare-shared">Every task they share ended the same way in both.</p>
          ) : (
            <>
              <h3 className="task-diff-title">
                Where they differ
                <span className="muted">
                  {formatCount(c.differ.length)} of {formatCount(c.shared)} tasks
                </span>
              </h3>
              <table className="task-diff">
                <thead>
                  <tr>
                    <th scope="col">Task</th>
                    <th scope="col">{na}</th>
                    <th scope="col">{nb}</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((d) => {
                    const asked = read.get(keyOf(d));
                    return (
                      <tr key={`${d.id} ${String(d.epoch)}`}>
                        <th scope="row">
                          {asked ? <Asks asked={asked} id={d.id} /> : <TaskId id={d.id} />}
                          {d.epoch !== null && <span className="muted">, epoch {d.epoch}</span>}
                        </th>
                        <td>
                          <span className={`outcome ${d.a.outcome}`}>{endText(d.a)}</span>
                        </td>
                        <td>
                          <span className={`outcome ${d.b.outcome}`}>{endText(d.b)}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {c.differ.length > FIRST_DIFFERENCES && (
                <button
                  type="button"
                  className="text-button task-diff-more"
                  aria-expanded={all}
                  onClick={() => {
                    setAll(!all);
                  }}
                >
                  {all ? 'Show fewer' : `Show all ${formatCount(c.differ.length)}`}
                </button>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

function Fact({ name, a, b }: { name: string; a: ReactNode; b: ReactNode }) {
  return (
    <div className="compare-fact">
      <dt>{name}</dt>
      <dd>{a}</dd>
      <dd>{b}</dd>
    </div>
  );
}

const MARKS = [0, 0.25, 0.5, 0.75, 1];

/** Both ranges on the one line from 0 to 100%, a lane each, with where they overlap shaded through both. */
function Lanes({
  a,
  b,
  names,
  entry,
}: {
  a: RunResult;
  b: RunResult;
  names: [string, string];
  entry: CatalogEntry | null;
}) {
  const published = comparable(entry);
  const shared: [number, number] | null =
    a.likely && b.likely && overlaps(a.likely, b.likely)
      ? [Math.max(a.likely[0], b.likely[0]), Math.min(a.likely[1], b.likely[1])]
      : null;
  const lane = (r: RunResult, name: string, side: 'a' | 'b') => {
    const s = share(r);
    return (
      <div className={`lane ${side}`}>
        <span className="lane-who">
          <span className="lane-name" title={name}>
            {name}
          </span>
          <span className="lane-model" title={modelOf(r) ?? undefined}>
            {modelOf(r) ?? 'model not known'}
          </span>
        </span>
        <span className="lane-plot">
          {/* In each lane's own plot, so it lines up with the ranges at every width. */}
          {shared && (
            <span className="lane-overlap" style={band(shared)}>
              {side === 'a' && <span className="lane-overlap-label">overlap</span>}
            </span>
          )}
          {r.likely && <span className="lane-range" style={band(r.likely)} />}
          {s !== null && <span className="lane-mark" style={{ left: at(s) }} />}
          {s === null && <span className="lane-none">no score</span>}
        </span>
        <span className="lane-score">{s === null ? '' : percent(s)}</span>
      </div>
    );
  };
  const total = formatCount(a.evalTasks);
  return (
    <>
      <div
        className="lanes"
        role="img"
        aria-label={
          a.attacks || b.attacks
            ? `${names[0]}: ${rangeLabel(a)}. ${names[1]}: ${rangeLabel(b)}.`
            : `${names[0]}: ${a.likely ? likelyText(a.likely) : 'no score'}. ${names[1]}: ${b.likely ? likelyText(b.likely) : 'no score'}.`
        }
      >
        {lane(a, names[0], 'a')}
        {lane(b, names[1], 'b')}
        <div className="lane lane-axis">
          <span />
          <span className="lane-plot">
            {published.map((p, i) => (
              <span
                // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list, where names can repeat.
                key={i}
                className="lane-tick"
                style={{ left: dotAt(p.score, 4) } satisfies CSSProperties}
                title={`${p.who} ${publishedText(p)}`}
              />
            ))}
            {MARKS.map((m) => (
              <span key={m} className="lane-label" style={{ left: at(m) }}>
                {percent(m)}
              </span>
            ))}
          </span>
          <span />
        </div>
      </div>
      <div className="lanes-about">
        {a.likely && b.likely && (
          <p>
            On all {total} tasks, {names[0]} would likely score {rangeText(a.likely)} and {names[1]}{' '}
            {rangeText(b.likely)}: the two bars. <HowItWorks />
          </p>
        )}
        <ul className="range-key">
          <li>
            <span className="key-mark" aria-hidden="true" />
            what each scored
          </li>
          {published.length > 0 && (
            <li>
              <span className="key-published" aria-hidden="true" />
              others&apos; published scores
            </li>
          )}
        </ul>
      </div>
    </>
  );
}
