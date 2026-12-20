import { useState } from 'react';
import { type CatalogEntry, FIRST_LOOK, type Outcome, type RunResult } from '../shared/api';
import { change, dateTime, likelyText, scoreText, shortDate, shortScore } from './format';
import { RunDetails } from './RunDetails';
import { Failure, Loading } from './ui';

interface Props {
  hasRepo: boolean;
  results: Outcome<RunResult[]> | null;
  agents: string[];
  catalog: CatalogEntry[];
  onReload: () => void;
}

interface Cell {
  agent: string;
  evalId: string;
}

const key = (agent: string, evalId: string): string => JSON.stringify([agent, evalId]);

export function ResultsView({ hasRepo, results, agents, catalog, onReload }: Props) {
  const [selected, setSelected] = useState<Cell | null>(null);

  const header = (
    <div className="view-header">
      <h1>Results</h1>
      {hasRepo && (
        <button type="button" onClick={onReload} disabled={results === null}>
          Refresh
        </button>
      )}
    </div>
  );

  if (!hasRepo) {
    return (
      <section className="view">
        {header}
        <p className="muted">Choose a repository to see the runs in it.</p>
      </section>
    );
  }
  if (results === null) {
    return (
      <section className="view">
        {header}
        <Loading>Reading the runs in this repository…</Loading>
      </section>
    );
  }
  if (!results.ok) {
    return (
      <section className="view">
        {header}
        <Failure outcome={results} />
      </section>
    );
  }

  const runs = results.value;
  // Newest first, as the engine lists them.
  const byCell = new Map<string, RunResult[]>();
  for (const r of runs) {
    const k = key(r.agent, r.evalId);
    byCell.set(k, [...(byCell.get(k) ?? []), r]);
  }
  const unsaved = [...new Set(runs.map((r) => r.agent))].filter((a) => !agents.includes(a));
  const rows = [...agents, ...unsaved];
  const ran = new Set(runs.map((r) => r.evalId));
  const columns = [
    ...catalog.filter((e) => ran.has(e.id)).map((e) => ({ id: e.id, title: e.title })),
    ...[...ran].filter((id) => !catalog.some((e) => e.id === id)).map((id) => ({ id, title: id })),
  ];

  const cellRuns = selected ? (byCell.get(key(selected.agent, selected.evalId)) ?? []) : [];

  return (
    <section className="view">
      {header}
      {runs.length === 0 ? (
        <p className="muted">
          No runs in this repository yet. Run an eval and its score shows here.
        </p>
      ) : (
        <>
          <p className="muted small-text">
            The newest run of each eval on each agent. Choose one to see every run of it.
          </p>
          <div className="grid-scroll">
            <table className="results-grid">
              <thead>
                <tr>
                  <th scope="col">Agent</th>
                  {columns.map((c) => (
                    <th key={c.id} scope="col" title={c.id}>
                      {c.title}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((agent) => (
                  <tr key={agent}>
                    <th scope="row">
                      <span className="name">{agent}</span>
                      {unsaved.includes(agent) && (
                        <span className="muted small-text"> not saved</span>
                      )}
                    </th>
                    {columns.map((c) => {
                      const newest = byCell.get(key(agent, c.id))?.[0];
                      const isSelected = selected?.agent === agent && selected.evalId === c.id;
                      return (
                        <td key={c.id}>
                          {newest ? (
                            <button
                              type="button"
                              className={`cell${isSelected ? ' selected' : ''}`}
                              aria-pressed={isSelected}
                              onClick={() => {
                                setSelected(isSelected ? null : { agent, evalId: c.id });
                              }}
                            >
                              <span className="cell-score">{shortScore(newest)}</span>
                              {newest.likely && (
                                <span className="cell-line">{likelyText(newest.likely)}</span>
                              )}
                              <span className="cell-line">
                                {shortDate(newest.when)}
                                {newest.graded < FIRST_LOOK && ' · first look'}
                              </span>
                            </button>
                          ) : (
                            <span className="muted" role="img" aria-label="No runs">
                              —
                            </span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {selected && cellRuns.length > 0 && (
        <>
          <h2>
            {columns.find((c) => c.id === selected.evalId)?.title ?? selected.evalId} on{' '}
            {selected.agent}
          </h2>
          <ul className="results">
            {cellRuns.map((r, i) => {
              const older = cellRuns[i + 1];
              const diff = older ? change(r, older) : null;
              return (
                <li key={r.log}>
                  <details className="result" open={i === 0}>
                    <summary>
                      <span className="result-heading">
                        <span>
                          <span className="name">{scoreText(r)}</span>
                          {r.likely && <span className="muted"> · {likelyText(r.likely)}</span>}
                          {diff && <span className="muted"> · {diff}</span>}
                        </span>
                        <span className="muted">{dateTime(r.when)}</span>
                      </span>
                    </summary>
                    <RunDetails result={r} />
                  </details>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}
