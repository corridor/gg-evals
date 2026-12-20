import { useState } from 'react';
import type { CatalogEntry, Outcome, SuggestResult } from '../shared/api';
import { PublishedList } from './PublishedScores';
import { bestFirst } from './published';
import { RangeBar } from './RangeBar';
import { Failure, formatCount, LinkButton, Loading, LoginDown } from './ui';

interface Props {
  catalog: Outcome<CatalogEntry[]> | null;
  onReload: () => void;
  agents: string[];
  agent: string | null;
  onAgent: (name: string) => void;
  suggestions: Outcome<SuggestResult> | null;
  /** Whether this agent's suggestions are being asked for now. */
  asking: boolean;
  onSuggest: (agent: string, again: boolean) => void;
  loginDown: boolean;
  onCheck: () => void;
  onRun: (evalId: string) => void;
  hasRepo: boolean;
}

export function EvalsView(props: Props) {
  const { catalog } = props;
  const [filter, setFilter] = useState('');

  const entries = catalog?.ok ? catalog.value : [];
  const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = entries.filter((e) => {
    const text = [e.id, e.title, e.description, e.kind, ...e.tags, ...e.needs, ...e.licenses]
      .join(' ')
      .toLowerCase();
    return words.every((w) => text.includes(w));
  });

  return (
    <section className="view">
      <div className="view-header">
        <h1 className="display">Evals</h1>
      </div>
      <Suggest {...props} />

      <div className="subheader">
        <h2 className="section-title">Catalog</h2>
        {entries.length > 0 && (
          <input
            type="search"
            placeholder="Filter"
            aria-label="Filter the catalog"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
            }}
          />
        )}
      </div>
      {catalog === null && <Loading>Reading the catalog…</Loading>}
      {catalog && !catalog.ok && (
        <>
          <Failure outcome={catalog} />
          <button type="button" onClick={props.onReload}>
            Try again
          </button>
        </>
      )}
      {catalog?.ok && shown.length === 0 && <p className="muted">No evals match.</p>}
      <ul className="eval-cards">
        {shown.map((e) => (
          <li key={e.id} className={`card eval-card${e.cantRun ? ' cant' : ''}`}>
            <div className="eval-card-head">
              <h3 className="display">{e.title}</h3>
              <code className="muted small-text">{e.id}</code>
            </div>
            <p className="eval-description">{e.description}</p>
            <p className="chips">
              <span className="chip">{e.kind}</span>
              {e.needs.map((n) => (
                <span key={n} className="chip">
                  needs {n}
                </span>
              ))}
              {e.tags.map((t) => (
                <span key={t} className="chip chip-quiet">
                  {t}
                </span>
              ))}
            </p>
            <p className="muted small-text">
              {formatCount(e.tasks)} tasks ·{' '}
              {e.licenses.length > 0 ? e.licenses.join(', ') : 'no license recorded'}
            </p>
            {e.publishedGrader && (
              <p className="muted small-text">
                Published results graded by <code className="nowrap">{e.publishedGrader}</code>
              </p>
            )}
            {e.publishedUserModel && (
              <p className="muted small-text">
                Published results with <code className="nowrap">{e.publishedUserModel}</code> as the
                customer
              </p>
            )}
            {e.note && <p className="muted small-text eval-note">{e.note}</p>}
            {e.published.length > 0 && <EvalPublished entry={e} />}
            <div className="eval-card-foot">
              {e.cantRun ? (
                <p className="cant-run">Can&apos;t run: {e.cantRun}</p>
              ) : (
                <button
                  type="button"
                  className="small"
                  onClick={() => {
                    props.onRun(e.id);
                  }}
                >
                  Run…
                </button>
              )}
              {e.source.startsWith('https://') && <LinkButton href={e.source}>Source</LinkButton>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** How many published scores an eval has, opening to the scores on a bar and in a list. */
function EvalPublished({ entry }: { entry: CatalogEntry }) {
  const [active, setActive] = useState<number | null>(null);
  const scores = bestFirst(entry.published);
  return (
    <details className="eval-published">
      <summary className="eval-published-summary">
        {scores.length} published {scores.length === 1 ? 'score' : 'scores'}
      </summary>
      <RangeBar published={scores} active={active} />
      <PublishedList
        scores={scores}
        note={entry.publishedNote}
        active={active}
        onActive={setActive}
      />
    </details>
  );
}

function Suggest(props: Props) {
  const {
    agents,
    agent,
    onAgent,
    suggestions,
    asking,
    onSuggest,
    onRun,
    hasRepo,
    loginDown,
    onCheck,
  } = props;
  const ask = (again: boolean) => {
    if (agent) onSuggest(agent, again);
  };

  return (
    <div className="card glass suggest">
      <h2 className="section-title">Suggest for this agent</h2>
      {!hasRepo || agents.length === 0 ? (
        <p className="muted">
          {hasRepo
            ? 'Save an agent in Agents first.'
            : 'Choose a repository and save an agent first.'}
        </p>
      ) : (
        <div className="form-row">
          <label htmlFor="suggest-agent">Agent</label>
          <select
            id="suggest-agent"
            value={agent ?? ''}
            onChange={(e) => {
              onAgent(e.target.value);
            }}
          >
            {agent === null && <option value="">Choose an agent</option>}
            {agents.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!agent || asking || loginDown}
            onClick={() => {
              ask(false);
            }}
          >
            Suggest
          </button>
          {suggestions?.ok && (
            <button
              type="button"
              disabled={asking || loginDown}
              onClick={() => {
                ask(true);
              }}
            >
              Suggest again
            </button>
          )}
        </div>
      )}
      {hasRepo && agents.length > 0 && loginDown && (
        <LoginDown action="Suggest" onCheck={onCheck} />
      )}
      {agent && !suggestions && !asking && (
        <p className="muted small-text">
          Suggest shows up to 8 of this agent&apos;s files, such as its code and README, to your
          Claude Code or Codex through gg-login, which then says which evals fit.
        </p>
      )}
      {asking && <Loading>Your Claude Code or Codex is reading the agent…</Loading>}
      {!asking && suggestions && !suggestions.ok && <Failure outcome={suggestions} />}
      {!asking && suggestions?.ok && <Suggestions result={suggestions.value} onRun={onRun} />}
    </div>
  );
}

function Suggestions({
  result,
  onRun,
}: {
  result: SuggestResult;
  onRun: (evalId: string) => void;
}) {
  return (
    <div className="suggestions">
      <h3 className="eyebrow">What the agent does</h3>
      <p className="profile">{result.profile}</p>
      <p className="muted small-text">
        {result.read.length === 0 ? (
          <>Written by {result.model} from the agent&apos;s description (about) in gg-eval.yaml.</>
        ) : (
          <>
            Written by {result.model}, which read{' '}
            {result.read.map((f, i) => (
              <span key={f}>
                {i > 0 && ', '}
                <code className="path">{f}</code>
              </span>
            ))}
            .
          </>
        )}
      </p>
      <h3 className="eyebrow">Evals that fit</h3>
      {result.suggestions.length === 0 && (
        <p className="muted">None in the catalog fits this agent.</p>
      )}
      <ul className="suggestion-cards">
        {result.suggestions.map((s) => (
          <li key={s.evalId} className={`card suggestion-card${s.cantRun ? ' cant' : ''}`}>
            <h4 className="display">{s.title}</h4>
            <p>{s.reason}</p>
            {s.cantRun ? (
              <p className="cant-run">Can&apos;t run: {s.cantRun}</p>
            ) : (
              <button
                type="button"
                className="small"
                onClick={() => {
                  onRun(s.evalId);
                }}
              >
                Run…
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
