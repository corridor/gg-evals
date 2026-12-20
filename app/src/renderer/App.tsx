import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  CatalogEntry,
  FindResult,
  Outcome,
  RunResult,
  Status,
  SuggestResult,
  TaskCount,
} from '../shared/api';
import { AgentsView } from './AgentsView';
import { EvalsView } from './EvalsView';
import { HomeView } from './HomeView';
import { advance, type Progress, STARTING } from './progress';
import { RunView } from './RunView';
import { Sidebar } from './Sidebar';
import { api, Loading } from './ui';

export type Section = 'home' | 'agents' | 'evals' | 'run';

export interface SessionRun {
  id: number;
  evalId: string;
  agent: string;
  tasks: TaskCount;
  repo: string;
  startedAt: number;
  finishedAt: number | null;
  outcome: Outcome<RunResult> | null;
  /** How far it has got, while it runs. Each run starts from nothing. */
  progress: Progress;
}

export interface RunChoice {
  agent: string | null;
  evalId: string | null;
}

let nextRunId = 1;

/** Suggestions are kept for each agent of each repository. */
export const suggestKey = (repo: string, agent: string) => JSON.stringify([repo, agent]);

const stopped = (outcome: Outcome<unknown>) => !outcome.ok && outcome.reason === 'cancelled';

const failed = (err: unknown): Outcome<never> => ({
  ok: false,
  reason: 'engine',
  error: String(err),
});

// Past this, the first call is taken to be uv installing the engine, and the window says so.
const SETUP_HINT_MS = 2000;

export function App() {
  const [section, setSection] = useState<Section>('home');
  const mainRef = useRef<HTMLElement>(null);
  // Each section opens at its top.
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the section changes.
  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
  }, [section]);
  const [status, setStatus] = useState<Outcome<Status> | null>(null);
  const [catalog, setCatalog] = useState<Outcome<CatalogEntry[]> | null>(null);
  const [recent, setRecent] = useState<string[]>([]);
  const [repo, setRepo] = useState<string | null>(null);
  const [found, setFound] = useState<Outcome<FindResult> | null>(null);
  const [finding, setFinding] = useState(false);
  const [choice, setChoice] = useState<RunChoice>({ agent: null, evalId: null });
  const [suggestions, setSuggestions] = useState<Record<string, Outcome<SuggestResult>>>({});
  const [asking, setAsking] = useState<Record<string, true>>({});
  const askingNow = useRef(new Set<string>());
  const [settingUp, setSettingUp] = useState(false);
  const [runs, setRuns] = useState<SessionRun[]>([]);
  const [results, setResults] = useState<Outcome<RunResult[]> | null>(null);
  // Answers about a repository that is no longer open are dropped.
  const openFolder = useRef<string | null>(null);

  // Progress is only ever for the run still going; there is one at a time.
  useEffect(
    () =>
      api.onRunProgress((event) => {
        setRuns((list) =>
          list.map((r) =>
            r.outcome === null ? { ...r, progress: advance(r.progress, event) } : r,
          ),
        );
      }),
    [],
  );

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
      // A find that was stopped because the person left the repository says nothing about it.
      if (openFolder.current !== folder || stopped(outcome)) return;
      setFound(outcome);
      setFinding(false);
    });
  }, []);

  const loadResults = useCallback((folder: string) => {
    setResults(null);
    void api.results(folder).then((outcome) => {
      if (openFolder.current === folder && !stopped(outcome)) setResults(outcome);
    });
  }, []);

  const openRepo = useCallback(
    (folder: string) => {
      const left = openFolder.current;
      if (left !== null && left !== folder) void api.leaveRepo(left);
      openFolder.current = folder;
      setRepo(folder);
      setFound(null);
      setChoice({ agent: null, evalId: null });
      find(folder);
      loadResults(folder);
    },
    [find, loadResults],
  );

  useEffect(() => {
    let answered = false;
    const hint = setTimeout(() => {
      if (!answered) setSettingUp(true);
    }, SETUP_HINT_MS);
    // The first engine call may set the engine up, so the others wait for it rather than each waiting on uv.
    void api.status().then((outcome) => {
      answered = true;
      clearTimeout(hint);
      setSettingUp(false);
      setStatus(outcome);
      void api.catalog().then(setCatalog);
      void api.recentRepos().then((list) => {
        setRecent(list);
        if (list[0] !== undefined) openRepo(list[0]);
      });
    });
    return () => {
      clearTimeout(hint);
    };
  }, [openRepo]);

  const chooseRepo = async () => {
    const folder = await api.chooseRepo();
    if (folder) {
      setRecent(await api.recentRepos());
      openRepo(folder);
    }
  };

  const listed = found?.ok ? found.value.listed : [];
  const agent =
    choice.agent !== null && listed.some((a) => a.name === choice.agent) ? choice.agent : null;
  const running = runs.find((r) => r.outcome === null) ?? null;

  const startRun = (
    evalId: string,
    agentName: string,
    tasks: TaskCount,
    userModel: string | null,
  ) => {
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
      progress: STARTING,
    };
    setRuns((list) => [entry, ...list]);
    void api
      .run(repo, evalId, agentName, tasks, userModel)
      .catch(failed)
      .then((outcome) => {
        setRuns((list) =>
          list.map((r) => (r.id === id ? { ...r, outcome, finishedAt: Date.now() } : r)),
        );
        if (outcome.ok && openFolder.current === repo) loadResults(repo);
      });
  };

  const suggest = (agentName: string, again: boolean) => {
    if (!repo) return;
    const key = suggestKey(repo, agentName);
    if (askingNow.current.has(key)) return;
    askingNow.current.add(key);
    setAsking((all) => ({ ...all, [key]: true }));
    void api
      .suggest(repo, agentName, again)
      .catch(failed)
      .then((outcome) => {
        askingNow.current.delete(key);
        setAsking((all) => {
          const rest = { ...all };
          delete rest[key];
          return rest;
        });
        if (!stopped(outcome)) setSuggestions((all) => ({ ...all, [key]: outcome }));
      });
  };

  const loginDown = status?.ok === true && !status.value.ggLogin.running;

  const goRun = (next: Partial<RunChoice>) => {
    setChoice((c) => ({ ...c, ...next }));
    setSection('run');
  };

  return (
    <div className="app">
      <Sidebar
        section={section}
        onSection={setSection}
        repo={repo}
        recent={recent}
        onPick={openRepo}
        onChoose={() => void chooseRepo()}
        agentCount={listed.length}
        running={running !== null}
        status={status}
        onCheck={checkStatus}
      />

      <main className="content" ref={mainRef}>
        {settingUp && <Loading>Setting up the engine. This happens once.</Loading>}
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
            suggestions={repo && agent ? (suggestions[suggestKey(repo, agent)] ?? null) : null}
            asking={repo !== null && agent !== null && asking[suggestKey(repo, agent)] === true}
            onSuggest={suggest}
            loginDown={loginDown}
            onCheck={checkStatus}
            onRun={(evalId) => {
              goRun({ evalId });
            }}
            hasRepo={repo !== null}
          />
        )}
        {section === 'home' && (
          <HomeView
            repo={repo}
            results={results}
            agents={listed.map((a) => a.name)}
            catalog={catalog?.ok ? catalog.value : []}
            onReload={() => {
              if (repo) loadResults(repo);
            }}
            onChoose={() => void chooseRepo()}
            onSection={setSection}
            onRun={(name) => {
              goRun({ agent: name });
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
            loginDown={loginDown}
            onCheck={checkStatus}
          />
        )}
      </main>
    </div>
  );
}
