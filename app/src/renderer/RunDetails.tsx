import { FIRST_LOOK, type RunResult } from '../shared/api';
import { correctCount, dateTime, likelyText, shortScore } from './format';
import { RangeBar } from './RangeBar';
import { api, CopyButton, formatCount, Message } from './ui';

const label = (name: string): string => name.replaceAll('_', ' ');

export function RunDetails({ result: r, hero = true }: { result: RunResult; hero?: boolean }) {
  const correct = correctCount(r);
  return (
    <div className="result-body">
      {hero && (
        <div className="hero">
          <p className="hero-score">
            <span className="number">
              {correct === null ? formatCount(r.graded) : shortScore(r)}
            </span>
            <span className="muted">{correct === null ? 'graded' : 'correct'}</span>
          </p>
          <RangeBar result={r} />
          <p className="hero-likely">
            {r.likely ? `On the whole eval, ${likelyText(r.likely)}.` : 'Nothing was graded.'}
            {r.graded < FIRST_LOOK && r.graded > 0 && (
              <span className="chip">first look: fewer than {FIRST_LOOK} tasks</span>
            )}
          </p>
        </div>
      )}
      <p className="breakdown">
        {r.scores.map((s) => (
          <span key={s.name}>
            <span className="breakdown-count">{formatCount(s.count)}</span> {label(s.name)}
          </span>
        ))}
        <span>
          <span className="breakdown-count">{formatCount(r.graded)}</span> graded
        </span>
      </p>

      <dl className="facts">
        <dt>Started</dt>
        <dd>{dateTime(r.when)}</dd>
        <dt>Grader</dt>
        <dd>
          <code>{r.grader}</code>
        </dd>
        {r.publishedGrader && r.publishedGrader !== r.grader && (
          <>
            <dt>Published grader</dt>
            <dd>
              <code>{r.publishedGrader}</code>
              <span className="muted">
                {' '}
                — to compare with the published results, grade with it from the command line.
              </span>
            </dd>
          </>
        )}
        <dt>Tokens</dt>
        <dd>
          Agent {r.agentTokens === null ? 'not reported' : formatCount(r.agentTokens)}, grader{' '}
          {formatCount(r.graderTokens ?? 0)}
        </dd>
        {r.fullRunTokens !== null && r.fullRunTokens > 0 && (
          <>
            <dt>All {formatCount(r.evalTasks)} tasks</dt>
            <dd>
              About {formatCount(r.fullRunTokens)} tokens
              {r.agentTokens === null ? ' for grading' : ''}
            </dd>
          </>
        )}
        <dt>Log</dt>
        <dd className="log">
          <code className="path">{r.log}</code>
          <span className="log-actions">
            <CopyButton text={r.log} />
            <button type="button" className="small" onClick={() => void api.showLog(r.log)}>
              Show in folder
            </button>
          </span>
        </dd>
      </dl>

      {r.note && <p>{r.note}</p>}

      {r.errors.length > 0 && (
        <Message tone="warning">
          <p>
            {r.errors.length} {r.errors.length === 1 ? 'task' : 'tasks'} failed and{' '}
            {r.errors.length === 1 ? 'was' : 'were'} not graded.
          </p>
          <ul className="errors">
            {r.errors.map((e, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: the list never changes order, and errors can repeat.
              <li key={i}>
                <pre className="plain">{e}</pre>
              </li>
            ))}
          </ul>
        </Message>
      )}
    </div>
  );
}
