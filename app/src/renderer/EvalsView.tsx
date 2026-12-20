import { useState } from 'react';
import type { CatalogEntry, Outcome, SuggestResult } from '../shared/api';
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
        <h1>Evals</h1>
      </div>
      <Suggest {...props} />

      <div className="subheader">
        <h2>Catalog</h2>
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
      <ul className="rows">
        {shown.map((e) => (
          <li key={e.id} className="row eval">
            <div className="row-text">
              <div className="row-title">
                <span className="name">{e.title}</span>
                <code className="muted">{e.id}</code>
              </div>
              <p>{e.description}</p>
              <p className="meta">
                {[
                  `${formatCount(e.tasks)} tasks`,
                  e.kind,
                  e.needs.length > 0 ? `needs ${e.needs.join(', ')}` : null,
                  e.licenses.length > 0 ? e.licenses.join(', ') : 'no license recorded',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
              {e.publishedGrader && (
                <p className="muted small-text">
                  Published results graded by <code>{e.publishedGrader}</code>
                </p>
              )}
              {e.tags.length > 0 && (
                <p className="tags">
                  {e.tags.map((t) => (
                    <span key={t} className="tag">
                      {t}
                    </span>
                  ))}
                </p>
              )}
              {e.note && <p className="muted">{e.note}</p>}
              {e.cantRun && <p className="cant-run">Can&apos;t run: {e.cantRun}</p>}
            </div>
            <div className="row-actions">
              {e.source.startsWith('https://') && <LinkButton href={e.source}>Source</LinkButton>}
              {!e.cantRun && (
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
            </div>
          </li>
        ))}
      </ul>
    </section>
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
    <div className="panel">
      <h2>Suggest for this agent</h2>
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
      <h3>What the agent does</h3>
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
      <h3>Evals that fit</h3>
      {result.suggestions.length === 0 && (
        <p className="muted">None in the catalog fits this agent.</p>
      )}
      <ul className="rows">
        {result.suggestions.map((s) => (
          <li key={s.evalId} className="row">
            <div className="row-text">
              <div className="row-title">
                <span className="name">{s.title}</span>
                <code className="muted">{s.evalId}</code>
              </div>
              <p>{s.reason}</p>
              {s.cantRun && <p className="cant-run">Can&apos;t run: {s.cantRun}</p>}
            </div>
            <div className="row-actions">
              {!s.cantRun && (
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
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
