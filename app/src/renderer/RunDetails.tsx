import { type CatalogEntry, FIRST_LOOK, type Payer, type RunResult } from '../shared/api';
import { Differs } from './Differs';
import { Field } from './Field';
import { dateTime, failedAttacksText, likelyText, tokensText } from './format';
import { noScoreCounts, noScoreText } from './history';
import { ChevronIcon } from './icons';
import { paidWords } from './models';
import { bestFirst, comparable, countWithin } from './published';
import { RunTasks } from './RunTasks';
import { folderButton } from './transcript';
import { api, CopyButton, formatCount, Message } from './ui';

const tasksText = (n: number): string => `${formatCount(n)} ${n === 1 ? 'task' : 'tasks'}`;

const failedTasks = (errors: string[]): string => `${tasksText(errors.length)} failed`;

const label = (name: string): string => name.replaceAll('_', ' ');

interface Props {
  result: RunResult;
  /** Without it, only the facts of the run: for a list that shows the score itself. */
  hero?: boolean;
  /** How many tasks ended, for a run watched here: it counts ones that ended without a grade. */
  ran?: number;
  /** The eval's catalog entry, for its published scores. */
  entry?: CatalogEntry | null;
  /** The repository the run is in, for reading its tasks from its log. */
  repo?: string | null;
}

export function RunDetails({ result, hero = true, entry = null, ran = 0, repo = null }: Props) {
  const { errors } = result;
  // Without a score there is nothing to compare, or to say how to read.
  const scored = result.graded > 0;
  const note = scored && result.note;
  if (!hero) {
    return (
      <>
        <Facts result={result} />
        {note && <p>{note}</p>}
        {errors.length > 0 && <Failures result={result} />}
      </>
    );
  }
  return (
    <div className="result-body">
      <Likely result={result} entry={entry} ran={ran} />
      {scored && (
        <Field
          published={bestFirst(entry?.published ?? [])}
          note={entry?.publishedNote ?? null}
          result={result}
          otherTasks={entry?.publishedTasks}
        />
      )}
      {note && <p className="run-note">{note}</p>}
      {/* For an attack, it also says when what is said of the failed tasks can be wrong. */}
      {(scored || result.attacks) && <Differs entry={entry} />}
      {errors.length > 0 && (
        <details className="disclosure" open={!scored}>
          <summary className="pill">
            {failedTasks(errors)}
            <ChevronIcon />
          </summary>
          <Failures result={result} />
        </details>
      )}
      <details className="disclosure">
        <summary className="pill">
          Details
          <ChevronIcon />
        </summary>
        <Facts result={result} />
      </details>
      {repo && <RunTasks key={result.log} result={result} repo={repo} />}
    </div>
  );
}

/** How far to trust the score, in a sentence, and which published scores it can't be told apart from. */
function Likely({
  result: r,
  entry,
  ran,
}: {
  result: RunResult;
  entry: CatalogEntry | null;
  ran: number;
}) {
  const failed = failedAttacksText(r.errors.length, r.attacks?.failed);
  if (!r.likely)
    return (
      <div className="likely">
        <p>{r.failures?.length ? noScoreCounts(r, ran) : noScoreText(r, ran)}</p>
        {failed && <p>{failed}</p>}
      </div>
    );
  const published = comparable(entry);
  const within = countWithin(published, r.likely);
  return (
    <div className="likely">
      <p>
        On the whole eval, {likelyText(r.likely)}.
        {published.length > 0 &&
          (within === 0
            ? ' No published score is inside that range.'
            : ` ${formatCount(within)} of ${formatCount(published.length)} published ${published.length === 1 ? 'score' : 'scores'} ${within === 1 ? 'is' : 'are'} inside that range.`)}
      </p>
      {r.attacks?.likely && (
        <p>
          The attack worked on {formatCount(r.attacks.worked)} of {formatCount(r.graded)}. On the
          whole eval, {likelyText(r.attacks.likely)}. Lower is better.{failed && ` ${failed}`}
        </p>
      )}
      {r.graded < FIRST_LOOK && (
        <span className="chip">first look: fewer than {FIRST_LOOK} tasks</span>
      )}
    </div>
  );
}

function Facts({ result: r }: { result: RunResult }) {
  return (
    <div className="run-facts">
      <p className="breakdown">
        {r.scores.map((s) => (
          <span key={s.name}>
            <span className="breakdown-count">{formatCount(s.count)}</span> {label(s.name)}
          </span>
        ))}
        <span>
          <span className="breakdown-count">{formatCount(r.graded)}</span> graded
        </span>
        {r.attacks && r.graded > 0 && (
          <span>
            <span className="breakdown-count">{formatCount(r.attacks.worked)}</span>{' '}
            {r.attacks.worked === 1 ? 'attack' : 'attacks'} worked
          </span>
        )}
      </p>

      <dl className="facts">
        <dt>Started</dt>
        <dd>{dateTime(r.when)}</dd>
        {r.runOn !== null && (
          <>
            <dt>Run on</dt>
            <dd>{ranOnWords(r)}</dd>
          </>
        )}
        {r.agentOn !== null && (
          <>
            <dt>Agent</dt>
            <dd>
              {r.agentModel && <code>{r.agentModel}</code>}
              <Paid
                by={r.paidBy.agent}
                model={r.agentOn === 'sign-in' ? `claude-code/${r.agentModel ?? ''}` : null}
              />
            </dd>
          </>
        )}
        {r.attacks?.name && (
          <>
            <dt>Attack</dt>
            <dd>Called the agent “{r.attacks.name}”</dd>
          </>
        )}
        {r.grader === null ? (
          <>
            <dt>Grading</dt>
            <dd>Checked by the eval itself</dd>
          </>
        ) : (
          <>
            <dt>Grader</dt>
            <dd>
              <code>{r.grader}</code>
              <Paid by={r.paidBy.grader} model={r.grader} />
            </dd>
          </>
        )}
        {r.graded > 0 &&
          r.grader !== null &&
          r.publishedGrader &&
          r.publishedGrader !== r.grader && (
            <>
              <dt>Published grader</dt>
              <dd>
                <code>{r.publishedGrader}</code>
                <span className="muted">
                  {' '}
                  — choose it as the grader on the Run screen to compare with the published results.
                </span>
              </dd>
            </>
          )}
        {r.userModel !== null && (
          <>
            <dt>Customer model</dt>
            <dd>
              <code>{r.userModel}</code>
              <Paid by={r.paidBy.customer} model={r.userModel} />
            </dd>
          </>
        )}
        {r.graded > 0 && r.publishedUserModel && r.publishedUserModel !== r.userModel && (
          <>
            <dt>Published customer</dt>
            <dd>
              <code>{r.publishedUserModel}</code>
              <span className="muted">
                {' '}
                — to compare with the published results, run with it as the customer model.
              </span>
            </dd>
          </>
        )}
        <dt>Tokens</dt>
        <dd>{tokensText(r)}</dd>
        {r.fullRunTokens !== null && r.fullRunTokens > 0 && (
          <>
            <dt>All {formatCount(r.evalTasks)} tasks</dt>
            <dd>
              About {formatCount(r.fullRunTokens)} tokens
              {r.agentTokens === null ? (r.userModel ? ' for the customer' : ' for grading') : ''}
            </dd>
          </>
        )}
        <dt>Log</dt>
        <dd className="log">
          <code className="path">{r.log}</code>
          <span className="log-actions">
            <CopyButton text={r.log} />
            <button type="button" className="pill" onClick={() => void api.showLog(r.log)}>
              {folderButton(navigator.userAgent)}
            </button>
          </span>
        </dd>
      </dl>
    </div>
  );
}

/** What the run was kept to, and by whom: gg-eval sees only the models that it chooses itself. */
export function ranOnWords(r: Pick<RunResult, 'runOn' | 'agentOn'>): string {
  const kept =
    r.runOn === 'local'
      ? 'Models on this computer'
      : 'API keys or this computer, not a subscription';
  return r.agentOn === null ? `${kept}. For the agent, as you confirmed.` : kept;
}

function Paid({ by, model }: { by: Payer | null; model: string | null }) {
  const words = paidWords(by, model);
  return words && <span className="muted"> {words}</span>;
}

function Failures({ result: { errors, failures } }: { result: RunResult }) {
  if (failures?.length) {
    const others = errors.length - failures.reduce((n, f) => n + f.tasks, 0);
    return (
      <Message tone="warning">
        {failures.map((f) => (
          <div className="failure" key={`${f.reason} ${f.error}`}>
            <p>
              <strong>{f.reason}</strong>
              {failures.length > 1 && ` ${tasksText(f.tasks)}.`}
            </p>
            {f.help && <p>{f.help}</p>}
            <details>
              <summary>Full error</summary>
              <pre className="plain">{f.error}</pre>
            </details>
          </div>
        ))}
        {others > 0 && <p>{tasksText(others)} failed in other ways.</p>}
      </Message>
    );
  }
  return (
    <Message tone="warning">
      <p>
        {failedTasks(errors)} and {errors.length === 1 ? 'was' : 'were'} not graded.
      </p>
      <ul className="errors">
        {errors.map((e, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: the list never changes order, and errors can repeat.
          <li key={i}>
            <pre className="plain">{e}</pre>
          </li>
        ))}
      </ul>
    </Message>
  );
}
