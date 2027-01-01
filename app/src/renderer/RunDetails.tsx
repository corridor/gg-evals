import type { CatalogEntry, Payer, RunResult } from '../shared/api';
import { Differs } from './Differs';
import { dateTime, modelsOf, tokensText } from './format';
import { sameGrader } from './grader';
import { ChevronIcon } from './icons';
import { paidWords } from './models';
import { RunTasks } from './RunTasks';
import { Scores } from './Scores';
import { folderButton } from './transcript';
import { api, CopyButton, formatCount, Message, Whole } from './ui';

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
  /** The one reason why there is no score is at the top. See Scores.tsx. */
  const saidFirst = result.likely === null && result.failures?.length === 1;
  const about = entry?.note ?? null;
  // The eval's own note is said before the run. Here it is under Details, and what is only true of this run is not.
  const [told, note] =
    about !== null && result.note?.startsWith(about)
      ? [about, result.note.slice(about.length).trim()]
      : [null, result.note];
  if (!hero) {
    return (
      <>
        <Facts result={result} />
        {scored && result.note && <p>{result.note}</p>}
        {errors.length > 0 && <Failures result={result} />}
      </>
    );
  }
  return (
    <div className="result-body">
      <Scores result={result} entry={entry} ran={ran} />
      {scored && note && <p className="run-note">{note}</p>}
      {/* For an attack, it also says when what is said of the failed tasks can be wrong. */}
      {(scored || result.attacks) && <Differs entry={entry} />}
      {errors.length > 0 && (
        <details className="disclosure" open={!scored && !saidFirst}>
          <summary className="pill">
            {failedTasks(errors)}
            <ChevronIcon />
          </summary>
          <Failures result={result} said={saidFirst} />
        </details>
      )}
      <details className="disclosure">
        <summary className="pill">
          Details
          <ChevronIcon />
        </summary>
        <Facts result={result} />
        {scored && told && <p className="run-note">{told}</p>}
      </details>
      {repo && (
        <RunTasks
          key={result.log}
          result={result}
          repo={repo}
          questions={entry?.kind === 'question'}
        />
      )}
    </div>
  );
}

function Facts({ result: r }: { result: RunResult }) {
  const models = r.otherModel?.model ?? modelsOf(r).join(', ');
  const grader =
    r.grader !== null && !sameGrader(r.publishedGrader, r.grader) ? r.publishedGrader : null;
  const customer = sameGrader(r.publishedUserModel, r.userModel) ? null : r.publishedUserModel;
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
        <dt>Agent model</dt>
        <dd>
          {models === '' ? (
            <span className="muted">Not reported by the agent</span>
          ) : (
            <code>
              <Whole>{models}</Whole>
            </code>
          )}
          {r.agentOn !== null && (
            <Paid
              by={r.paidBy.agent}
              model={r.agentOn === 'sign-in' ? `claude-code/${r.agentModel ?? ''}` : null}
            />
          )}
          {r.otherModel && <Paid by={r.paidBy.agent} model={r.otherModel.model} />}
        </dd>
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
              <code>
                <Whole>{r.grader}</Whole>
              </code>
              <Paid by={r.paidBy.grader} model={r.grader} />
            </dd>
          </>
        )}
        {r.userModel !== null && (
          <>
            <dt>Customer model</dt>
            <dd>
              <code>
                <Whole>{r.userModel}</Whole>
              </code>
              <Paid by={r.paidBy.customer} model={r.userModel} />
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

      {r.graded > 0 && (grader || customer) && (
        <>
          <h3 className="facts-title">Published scores</h3>
          <dl className="facts">
            {grader && (
              <>
                <dt>Their grader</dt>
                <dd>
                  <code>
                    <Whole>{grader}</Whole>
                  </code>
                  <span className="muted"> Choose it next time to compare.</span>
                </dd>
              </>
            )}
            {customer && (
              <>
                <dt>Their customer</dt>
                <dd>
                  <code>
                    <Whole>{customer}</Whole>
                  </code>
                  <span className="muted"> Choose it next time to compare.</span>
                </dd>
              </>
            )}
          </dl>
        </>
      )}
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

function Failures({
  result: { errors, failures },
  said = false,
}: {
  result: RunResult;
  said?: boolean;
}) {
  if (failures?.length) {
    const others = errors.length - failures.reduce((n, f) => n + f.tasks, 0);
    return (
      <Message tone="warning">
        {failures.map((f) => (
          <div className="failure" key={`${f.reason} ${f.error}`}>
            {!said && (
              <p>
                <strong>
                  {f.reason}
                  {failures.length > 1 && !f.reason.endsWith('.') && '.'}
                </strong>
                {failures.length > 1 && ` ${tasksText(f.tasks)}.`}
              </p>
            )}
            {!said && f.help && <p>{f.help}</p>}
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
