import { useState } from 'react';
import type { FindResult, FoundAgent, Outcome } from '../shared/api';
import { Failure, Loading, Message } from './ui';

interface Props {
  repo: string | null;
  found: Outcome<FindResult> | null;
  finding: boolean;
  selected: string | null;
  onSelect: (name: string) => void;
  onFindAgain: () => void;
  onAdd: (names: string[]) => Promise<Outcome<null> | null>;
  onSuggest: (name: string) => void;
  onRun: (name: string) => void;
  onChoose: () => void;
}

export function AgentsView(props: Props) {
  const { repo, found, finding } = props;
  if (!repo) {
    return (
      <section className="view textured">
        <div className="view-header">
          <h1 className="display">Agents</h1>
        </div>
        <div className="empty card">
          <p>
            Choose your repository&apos;s folder. gg-eval looks through it for agents it can run,
            and only reads files.
          </p>
          <button type="button" className="primary" onClick={props.onChoose}>
            Choose folder…
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="view">
      <div className="view-header">
        <h1 className="display">Agents</h1>
        <button type="button" onClick={props.onFindAgain} disabled={finding}>
          Find again
        </button>
      </div>
      {finding && <Loading>Looking through the repository…</Loading>}
      {!finding && found && !found.ok && <Failure outcome={found} />}
      {!finding && found?.ok && <Found {...props} result={found.value} />}
    </section>
  );
}

function Found({
  result,
  selected,
  onSelect,
  onAdd,
  onSuggest,
  onRun,
}: Props & { result: FindResult }) {
  const [adding, setAdding] = useState<string[]>([]);
  const [addError, setAddError] = useState<Outcome<null> | null>(null);

  const add = async (names: string[]) => {
    setAdding(names);
    setAddError(null);
    const outcome = await onAdd(names);
    setAdding([]);
    if (outcome && !outcome.ok) setAddError(outcome);
  };

  const nothing = result.listed.length === 0 && result.found.length === 0;

  return (
    <>
      <h2 className="section-title">Saved in gg-eval.yaml</h2>
      {result.listed.length === 0 ? (
        <p className="muted">None yet. Add one that gg-eval found below.</p>
      ) : (
        <div className="rows" role="listbox" aria-label="Saved agents">
          {result.listed.map((a) => (
            <div
              key={a.name}
              role="option"
              aria-selected={selected === a.name}
              className={`row selectable${selected === a.name ? ' selected' : ''}`}
              tabIndex={0}
              onClick={() => {
                onSelect(a.name);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onSelect(a.name);
                }
              }}
            >
              <AgentText agent={a} />
              <div className="row-actions">
                <button
                  type="button"
                  className="small"
                  onClick={(e) => {
                    e.stopPropagation();
                    onSuggest(a.name);
                  }}
                >
                  Suggest evals
                </button>
                <button
                  type="button"
                  className="small"
                  onClick={(e) => {
                    e.stopPropagation();
                    onRun(a.name);
                  }}
                >
                  Run an eval
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {result.found.length > 0 && (
        <>
          <div className="subheader">
            <h2 className="section-title">Found</h2>
            {result.found.length > 1 && (
              <button
                type="button"
                className="small"
                disabled={adding.length > 0}
                onClick={() => void add(result.found.map((a) => a.name))}
              >
                Add all
              </button>
            )}
          </div>
          {addError && !addError.ok && <Failure outcome={addError} />}
          <ul className="rows">
            {result.found.map((a) => (
              <li key={a.name} className="row">
                <AgentText agent={a} />
                <div className="row-actions">
                  <button
                    type="button"
                    className="small"
                    disabled={adding.length > 0}
                    onClick={() => void add([a.name])}
                  >
                    {adding.includes(a.name) ? 'Adding…' : 'Add'}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {nothing && (
        <p className="muted">
          No agents found that gg-eval can run. gg-eval finds LangGraph, Deep Agents and Claude Code
          agents so far. Add others to gg-eval.yaml yourself.
        </p>
      )}

      {result.outOfReach.length > 0 && (
        <>
          <h2 className="section-title">
            Code that builds an agent gg-eval can&apos;t run as it is
          </h2>
          <ul className="rows">
            {result.outOfReach.map((o) => (
              <li key={`${o.file}:${String(o.line)}`} className="row">
                <div className="row-text">
                  <code className="path">
                    {o.file}:{o.line}
                  </code>
                  <p className="muted">{o.why}</p>
                </div>
              </li>
            ))}
          </ul>
          <p className="muted small-text">
            To run one, write a function that takes no arguments and returns the agent, then find
            again.
          </p>
        </>
      )}

      {result.problems.length > 0 && (
        <>
          <h2 className="section-title">Problems</h2>
          {result.problems.map((p, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the list never changes order, and problems can repeat.
            <Message key={i} tone="warning">
              <pre className="plain">{p}</pre>
            </Message>
          ))}
        </>
      )}
    </>
  );
}

function AgentText({ agent }: { agent: FoundAgent }) {
  return (
    <div className="row-text">
      <div className="row-title">
        <span className="name display">{agent.name}</span>
        <span className="chip">{agent.type}</span>
      </div>
      {agent.about && <p className="muted">{agent.about}</p>}
    </div>
  );
}
