import { useState } from 'react';
import { type CatalogEntry, FIRST_LOOK, type RunResult } from '../shared/api';
import { correctCount, dateTime, likelyText, shortScore, tokensText } from './format';
import { PublishedList } from './PublishedScores';
import { bestFirst } from './published';
import { RangeBar } from './RangeBar';
import { api, CopyButton, formatCount, Message } from './ui';

const label = (name: string): string => name.replaceAll('_', ' ');

interface Props {
  result: RunResult;
  hero?: boolean;
  /** The eval's catalog entry, for its published scores. */
  entry?: CatalogEntry | null;
}

export function RunDetails({ result: r, hero = true, entry = null }: Props) {
  const correct = correctCount(r);
  const [active, setActive] = useState<number | null>(null);
  const published = bestFirst(entry?.published ?? []);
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
          <RangeBar result={r} published={published} active={active} />
          <p className="hero-likely">
            {r.likely ? `On the whole eval, ${likelyText(r.likely)}.` : 'Nothing was graded.'}
            {r.graded < FIRST_LOOK && r.graded > 0 && (
              <span className="chip">first look: fewer than {FIRST_LOOK} tasks</span>
            )}
          </p>
          <PublishedList
            scores={published}
            note={entry?.publishedNote ?? null}
            active={active}
            onActive={setActive}
          />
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
            </dd>
          </>
        )}
        {r.grader !== null && r.publishedGrader && r.publishedGrader !== r.grader && (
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
        {r.userModel !== null && (
          <>
            <dt>Customer model</dt>
            <dd>
              <code>{r.userModel}</code>
            </dd>
          </>
        )}
        {r.publishedUserModel && r.publishedUserModel !== r.userModel && (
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
