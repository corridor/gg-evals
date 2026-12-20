import { FIRST_LOOK, type RunResult } from '../shared/api';
import { dateTime, likelyText } from './format';
import { api, CopyButton, formatCount, Message } from './ui';

const label = (name: string): string => name.replaceAll('_', ' ');

export function RunDetails({ result: r }: { result: RunResult }) {
  return (
    <div className="result-body">
      <div className="scores">
        {r.scores.map((s) => (
          <div key={s.name} className={`score${s.name === 'correct' ? ' score-main' : ''}`}>
            <span className="score-count">{formatCount(s.count)}</span>
            <span className="score-label">{label(s.name)}</span>
          </div>
        ))}
        <div className="score">
          <span className="score-count">{formatCount(r.graded)}</span>
          <span className="score-label">graded</span>
        </div>
      </div>
      {r.likely && <p>On the whole eval, {likelyText(r.likely)}.</p>}
      {r.graded < FIRST_LOOK && (
        <p className="muted small-text">Fewer than {FIRST_LOOK} tasks is only a first look.</p>
      )}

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
          {formatCount(r.graderTokens)}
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
