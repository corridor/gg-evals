import { useCallback, useEffect, useRef, useState } from 'react';
import type { CatalogEntry, FindResult, Outcome, RunResult, Status, SuggestResult, TaskCount } from '../shared/api';
import { AgentsView } from './AgentsView';
import { EvalsView } from './EvalsView';
import { RepoBar } from './RepoBar';
import { ResultsView } from './ResultsView';
import { RunView } from './RunView';
import { StatusLine } from './StatusLine';
import { api } from './ui';

export type Section = 'agents' | 'evals' | 'run' | 'results';

export interface SessionRun {
  id: number;
  evalId: string;
  agent: string;
  tasks: TaskCount;
  repo: string;
  startedAt: number;
  finishedAt: number | null;
  outcome: Outcome<RunResult> | null;
}

export interface RunChoice {
  agent: string | null;
  evalId: string | null;
}

const SECTIONS: { id: Section; label: string }[] = [
  { id: 'agents', label: 'Agents' },
  { id: 'evals', label: 'Evals' },
  { id: 'run', label: 'Run' },
  { id: 'results', label: 'Results' },
];

let nextRunId = 1;

export function App() {
  const [section, setSection] = useState<Section>('agents');
  const [status, setStatus] = useState<Outcome<Status> | null>(null);
  const [catalog, setCatalog] = useState<Outcome<CatalogEntry[]> | null>(null);
  const [recent, setRecent] = useState<string[]>([]);
  const [repo, setRepo] = useState<string | null>(null);
  const [found, setFound] = useState<Outcome<FindResult> | null>(null);
  const [finding, setFinding] = useState(false);
  const [choice, setChoice] = useState<RunChoice>({ agent: null, evalId: null });
  const [suggestions, setSuggestions] = useState<Record<string, Outcome<SuggestResult>>>({});
  const [runs, setRuns] = useState<SessionRun[]>([]);
  const [results, setResults] = useState<Outcome<RunResult[]> | null>(null);
  // Answers about a repository that is no longer open are dropped.
  const openFolder = useRef<string | null>(null);

  const checkStatus = () => {
    setStatus(null);
    void api.status().then(setStatus);
  };

  const loadCatalog = () => {
    setCatalog(null);
    void api.catalog().then(setCatalog);
  };

  const find = useCallback((folder: string) => {
    setFinding(true);
    void api.find(folder).then((outcome) => {
      if (openFolder.current !== folder) return;
      setFound(outcome);
      setFinding(false);
    });
  }, []);

  const loadResults = useCallback((folder: string) => {
    setResults(null);
    void api.results(folder).then((outcome) => {
      if (openFolder.current === folder) setResults(outcome);
    });
  }, []);

  const openRepo = useCallback(
    (folder: string) => {
      const left = openFolder.current;
      if (left !== null && left !== folder) void api.leaveRepo(left);
      openFolder.current = folder;
      setRepo(folder);
      setFound(null);
      setSuggestions({});
      setChoice({ agent: null, evalId: null });
      find(folder);
      loadResults(folder);
    },
    [find, loadResults],
  );

  useEffect(() => {
    void api.status().then(setStatus);
    void api.catalog().then(setCatalog);
    void api.recentRepos().then((list) => {
      setRecent(list);
      if (list[0] !== undefined) openRepo(list[0]);
    });
  }, [openRepo]);

  const chooseRepo = async () => {
    const folder = await api.chooseRepo();
    if (folder) {
      setRecent(await api.recentRepos());
      openRepo(folder);
    }
  };

  const listed = found?.ok ? found.value.listed : [];
  const agent = choice.agent !== null && listed.some((a) => a.name === choice.agent) ? choice.agent : null;
  const running = runs.find((r) => r.outcome === null) ?? null;

  const startRun = (evalId: string, agentName: string, tasks: TaskCount) => {
    if (!repo || running) return;
    const id = nextRunId++;
    const entry: SessionRun = {
      id,
      evalId,
      agent: agentName,
      tasks,
      repo,
      startedAt: Date.now(),
      finishedAt: null,
      outcome: null,
    };
    setRuns((list) => [entry, ...list]);
    void api
      .run(repo, evalId, agentName, tasks)
      .catch((err: unknown): Outcome<RunResult> => ({ ok: false, reason: 'engine', error: String(err) }))
      .then((outcome) => {
        setRuns((list) => list.map((r) => (r.id === id ? { ...r, outcome, finishedAt: Date.now() } : r)));
        if (outcome.ok && openFolder.current === repo) loadResults(repo);
      });
  };

  const suggest = (agentName: string, again: boolean) => {
    if (!repo) return Promise.resolve();
    return api.suggest(repo, agentName, again).then((outcome) => {
      if (openFolder.current !== repo) return;
      setSuggestions((all) => ({ ...all, [agentName]: outcome }));
    });
  };

  const goRun = (next: Partial<RunChoice>) => {
    setChoice((c) => ({ ...c, ...next }));
    setSection('run');
  };

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">gg-eval</div>
        <nav aria-label="Sections">
          {SECTIONS.map((s) => (
            <button
              key={s.id}
              type="button"
              className={`nav-item${section === s.id ? ' active' : ''}`}
              aria-current={section === s.id ? 'page' : undefined}
              onClick={() => {
                setSection(s.id);
              }}
            >
              <span>{s.label}</span>
              {s.id === 'agents' && listed.length > 0 && <span className="count">{listed.length}</span>}
              {s.id === 'run' && running && <span className="count">running</span>}
            </button>
          ))}
        </nav>
        <StatusLine status={status} onCheck={checkStatus} />
      </aside>

      <main className="content">
        <RepoBar repo={repo} recent={recent} onPick={openRepo} onChoose={() => void chooseRepo()} />
        {section === 'agents' && (
          <AgentsView
            repo={repo}
            found={found}
            finding={finding}
            selected={agent}
            onSelect={(name) => {
              setChoice((c) => ({ ...c, agent: name }));
            }}
            onFindAgain={() => {
              if (repo) find(repo);
            }}
            onAdd={async (names) => {
              if (!repo) return null;
              const outcome = await api.add(repo, names);
              if (outcome.ok && openFolder.current === repo) find(repo);
              return outcome;
            }}
            onSuggest={(name) => {
              setChoice((c) => ({ ...c, agent: name }));
              setSection('evals');
            }}
            onRun={(name) => {
              goRun({ agent: name });
            }}
            onChoose={() => void chooseRepo()}
          />
        )}
        {section === 'evals' && (
          <EvalsView
            catalog={catalog}
            onReload={loadCatalog}
            agents={listed.map((a) => a.name)}
            agent={agent}
            onAgent={(name) => {
              setChoice((c) => ({ ...c, agent: name }));
            }}
            suggestions={agent ? (suggestions[agent] ?? null) : null}
            onSuggest={suggest}
            onRun={(evalId) => {
              goRun({ evalId });
            }}
            hasRepo={repo !== null}
          />
        )}
        {section === 'results' && (
          <ResultsView
            hasRepo={repo !== null}
            results={results}
            agents={listed.map((a) => a.name)}
            catalog={catalog?.ok ? catalog.value : []}
            onReload={() => {
              if (repo) loadResults(repo);
            }}
          />
        )}
        {section === 'run' && (
          <RunView
            repo={repo}
            agents={listed.map((a) => a.name)}
            catalog={catalog?.ok ? catalog.value : []}
            choice={{ agent, evalId: choice.evalId }}
            onChoice={(next) => {
              setChoice((c) => ({ ...c, ...next }));
            }}
            runs={runs}
            running={running}
            onStart={startRun}
          />
        )}
      </main>
    </div>
  );
}
