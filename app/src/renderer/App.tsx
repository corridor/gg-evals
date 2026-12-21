import { useCallback, useEffect, useRef, useState } from 'react';
import {
  type CatalogEntry,
  DEFAULT_TASKS,
  type FindResult,
  type Outcome,
  type RunResult,
  type Status,
  type SuggestResult,
  type TaskCount,
} from '../shared/api';
import { GG_LOGIN_STARTING, type GgLoginService } from '../shared/gg-login';
import { AgentsView } from './AgentsView';
import { Composer, type Draft } from './Composer';
import { EvalsView } from './EvalsView';
import { moreTasks } from './evals';
import { folderName } from './format';
import { againGrader, loginBlocks, loginNeeds } from './grader';
import { partnerOf } from './history';
import { lostText, readyFrom } from './login-steps';
import { advance, STARTING } from './progress';
import { type ResultsPlace, ResultsView } from './ResultsView';
import { RunCard } from './RunCard';
import {
  canRunAgain,
  choiceInFolder,
  recentRuns,
  type SessionRun,
  type ShownRun,
  shownAfter,
  shownFor,
} from './recent';
import { Sidebar } from './Sidebar';
import { countsOf, MAX_TILES, nextTiles, resultCounts, total } from './task-tiles';
import { api, Loading } from './ui';
import { useWindowBridge } from './window-bridge';

export type Section = 'results' | 'agents' | 'evals' | 'run';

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
  const [section, setSection] = useState<Section>('run');
  // The run on the Run screen, or null for the composer.
  const [shown, setShown] = useState<ShownRun | null>(null);
  const [place, setPlace] = useState<ResultsPlace>({ at: 'list' });
  const [agentOpen, setAgentOpen] = useState<string | null>(null);
  const mainRef = useRef<HTMLElement>(null);
  // Each section opens at its top.
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the section or what it shows changes.
  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
  }, [section, shown, place, agentOpen]);
  const [status, setStatus] = useState<Outcome<Status> | null>(null);
  const [checking, setChecking] = useState(false);
  const [catalog, setCatalog] = useState<Outcome<CatalogEntry[]> | null>(null);
  const [recent, setRecent] = useState<string[]>([]);
  const [starting, setStarting] = useState(true);
  const [repo, setRepo] = useState<string | null>(null);
  const [found, setFound] = useState<Outcome<FindResult> | null>(null);
  const [finding, setFinding] = useState(false);
  const [choice, setChoice] = useState<RunChoice>({ agent: null, evalId: null });
  const [draft, setDraft] = useState<Draft>({ tasks: DEFAULT_TASKS, customers: {}, graders: {} });
  const [suggestions, setSuggestions] = useState<Record<string, Outcome<SuggestResult>>>({});
  const [asking, setAsking] = useState<Record<string, true>>({});
  const askingNow = useRef(new Set<string>());
  const [settingUp, setSettingUp] = useState(false);
  // A folder chosen from Open Recent that is no longer there.
  const [gone, setGone] = useState<string | null>(null);
  const [runs, setRuns] = useState<SessionRun[]>([]);
  const [results, setResults] = useState<Outcome<RunResult[]> | null>(null);
  const choiceNow = useRef(choice);
  choiceNow.current = choice;
  const draftNow = useRef(draft);
  draftNow.current = draft;
  // Answers about a repository that is no longer open are dropped.
  const openFolder = useRef<string | null>(null);

  // Progress is only ever for the run still going; there is one at a time.
  useEffect(
    () =>
      api.onRunProgress((event) => {
        setRuns((list) =>
          list.map((r) => {
            if (r.outcome !== null) return r;
            const progress = advance(r.progress, event);
            const few = progress.tasks !== null && progress.tasks <= MAX_TILES;
            return { ...r, progress, tiles: few ? nextTiles(r.tiles, countsOf(progress)) : [] };
          }),
        );
      }),
    [],
  );

  // One look at the status at a time: a second ask while one is out waits for that one.
  const statusCheck = useRef<Promise<void> | null>(null);
  const catalogNow = useRef(catalog);
  catalogNow.current = catalog;
  /** A quiet check doesn't say it is checking, for the looks the app takes by itself. */
  const checkStatus = (quiet = false): Promise<void> => {
    if (!quiet) setChecking(true);
    statusCheck.current ??= api
      .status()
      .catch(failed)
      .then((outcome) => {
        statusCheck.current = null;
        setStatus(outcome);
        // An engine that answers again has a catalog to read again.
        const known = catalogNow.current;
        if (outcome.ok && known && !known.ok) loadCatalog();
      });
    return statusCheck.current.finally(() => {
      if (!quiet) setChecking(false);
    });
  };
  const checkQuietly = () => checkStatus(true);
  const ready = readyFrom(status);

  // gg-login as the main process keeps it running. Once it answers, the engine's status is looked at again.
  const [service, setService] = useState<GgLoginService>(GG_LOGIN_STARTING);
  // biome-ignore lint/correctness/useExhaustiveDependencies: checkStatus reads what it needs through refs.
  useEffect(() => {
    const heard = (next: GgLoginService) => {
      setService(next);
      if (next.state === 'ours' || next.state === 'theirs') void checkStatus(true);
    };
    const off = api.onGgLogin(heard);
    void api.ggLogin().then(setService);
    return off;
  }, []);
  const retryGgLogin = () => {
    setService(GG_LOGIN_STARTING);
    void api.retryGgLogin().then(setService);
  };

  // gg-login going away after it was ready is said where the person is, until it is ready again.
  const [loginLost, setLoginLost] = useState(false);
  // Asked for from the bar: the Run card then shows the guide whatever the run needs.
  const [guideAsked, setGuideAsked] = useState(false);
  const wasReady = useRef(false);
  useEffect(() => {
    if (ready === null) return;
    if (ready) {
      setLoginLost(false);
      setGuideAsked(false);
    } else if (wasReady.current) setLoginLost(true);
    wasReady.current = ready;
  }, [ready]);
  const lost = loginLost && status ? lostText(status) : null;
  const loginStopped = loginLost && status?.ok === true && !status.value.ggLogin.running;
  // Coming back to the window, from a terminal perhaps, is when gg-login may have been stopped.
  // And, once it has gone, whether it is back.
  const lookAgain = useRef<boolean | null>(ready);
  lookAgain.current = ready || loginLost;
  // biome-ignore lint/correctness/useExhaustiveDependencies: checkStatus reads what it needs through refs.
  useEffect(() => {
    const back = () => {
      if (lookAgain.current === true) void checkStatus(true);
    };
    window.addEventListener('focus', back);
    return () => {
      window.removeEventListener('focus', back);
    };
  }, []);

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

  // The last answer stays up while the runs are read again, so the sidebar doesn't empty and fill.
  const loadResults = useCallback((folder: string) => {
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
      setResults(null);
      setShown(null);
      setPlace({ at: 'list' });
      setAgentOpen(null);
      const kept = choiceInFolder(left, folder, choiceNow.current, draftNow.current);
      setChoice(kept.choice);
      setDraft(kept.draft);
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
        setStarting(false);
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

  // The composer's Start, while it can start, for the menu bar.
  const startNow = useRef<(() => void) | null>(null);
  const [canStart, setCanStart] = useState(false);
  const onCanStart = useCallback((start: (() => void) | null) => {
    startNow.current = start;
    setCanStart(start !== null);
  }, []);

  const listed = found?.ok ? found.value.listed : [];
  const chosen = listed.some((a) => a.name === choice.agent) ? choice.agent : null;
  // With one agent there is nothing to choose.
  const agent = chosen ?? (listed.length === 1 ? (listed[0]?.name ?? null) : null);
  const running = runs.find((r) => r.outcome === null) ?? null;

  const startRun = (
    evalId: string,
    agentName: string,
    tasks: TaskCount,
    userModel: string | null,
    grader: string | null,
  ) => {
    if (!repo || running) return;
    const id = nextRunId++;
    const entry: SessionRun = {
      id,
      evalId,
      agent: agentName,
      tasks,
      userModel,
      grader,
      repo,
      startedAt: Date.now(),
      finishedAt: null,
      outcome: null,
      progress: STARTING,
      tiles: [],
    };
    setRuns((list) => [entry, ...list]);
    setShown({ id });
    setSection('run');
    void api
      .run(repo, evalId, agentName, tasks, userModel, grader)
      .catch(failed)
      .then((outcome) => {
        setRuns((list) =>
          list.map((r) => (r.id === id ? { ...r, outcome, finishedAt: Date.now() } : r)),
        );
        if (outcome.ok && openFolder.current === repo) loadResults(repo);
        // A run that failed may have failed for gg-login.
        if (!outcome.ok) void checkStatus(true);
      });
  };

  const addAgents = async (names: string[]) => {
    if (!repo) return null;
    const outcome = await api.add(repo, names);
    if (outcome.ok && openFolder.current === repo) find(repo);
    return outcome;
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
        if (!outcome.ok && !stopped(outcome)) void checkStatus(true);
      });
  };

  const entries = catalog?.ok ? catalog.value : [];
  const saved = results?.ok ? results.value : [];
  const recentList = recentRuns(runs, saved);

  /** To the composer, with what is already decided filled in. */
  const compose = (next: Partial<RunChoice>) => {
    setChoice((c) => ({ ...c, ...next }));
    setShown(null);
    setSection('run');
  };

  const goTo = (next: Section) => {
    setShown(shownAfter(next, shown, running));
    // A section's own item goes back to its start.
    if (next === 'results') setPlace({ at: 'list' });
    if (next === 'agents') setAgentOpen(null);
    setSection(next);
  };

  useWindowBridge(
    { canStart, canCancel: running !== null, section, folder: repo },
    {
      openFolder: () => void chooseRepo(),
      // The main process's list is the one the menu showed.
      openRecent: (folder) => {
        void api.recentRepos().then((list) => {
          setRecent(list);
          if (list.includes(folder)) {
            setGone(null);
            openRepo(folder);
          } else setGone(folder);
        });
      },
      recentChanged: () => {
        void api.recentRepos().then(setRecent);
      },
      show: goTo,
      start: () => startNow.current?.(),
      cancel: () => void api.cancelRun(),
    },
  );

  const shownRun = shown && 'id' in shown ? (runs.find((r) => r.id === shown.id) ?? null) : null;
  const shownResult = shownRun
    ? shownRun.outcome?.ok
      ? shownRun.outcome.value
      : null
    : shown && 'log' in shown
      ? (saved.find((r) => r.log === shown.log) ?? null)
      : null;

  const runScreen = () => {
    const evalId = shownRun?.evalId ?? shownResult?.evalId;
    const agentName = shownRun?.agent ?? shownResult?.agent;
    if (evalId === undefined || agentName === undefined) {
      return (
        <Composer
          starting={starting}
          repo={repo}
          recent={recent}
          onOpenRepo={openRepo}
          onChooseRepo={() => void chooseRepo()}
          found={found}
          finding={finding}
          onFindAgain={() => {
            if (repo) find(repo);
          }}
          onAdd={addAgents}
          onAgents={() => {
            goTo('agents');
          }}
          agents={listed.map((a) => ({ name: a.name, hint: a.about ?? a.type, type: a.type }))}
          catalog={catalog}
          onReloadCatalog={loadCatalog}
          choice={{ agent, evalId: choice.evalId }}
          onChoice={(next) => {
            setChoice((c) => ({ ...c, ...next }));
          }}
          draft={draft}
          onDraft={(next) => {
            setDraft((d) => ({ ...d, ...next }));
          }}
          results={saved}
          suggestions={repo && agent ? (suggestions[suggestKey(repo, agent)] ?? null) : null}
          asking={repo !== null && agent !== null && asking[suggestKey(repo, agent)] === true}
          onSuggest={suggest}
          status={status}
          checking={checking}
          onCheck={() => void checkStatus()}
          onPoll={checkQuietly}
          loginStopped={loginStopped}
          service={service}
          onRetryGgLogin={retryGgLogin}
          guideAsked={guideAsked}
          running={running !== null}
          onShowRunning={() => {
            if (running) setShown({ id: running.id });
          }}
          onStart={startRun}
          onCanStart={onCanStart}
        />
      );
    }
    const ran = shownResult ? total(resultCounts(shownResult, shownRun?.progress.done)) : 0;
    const tasks = shownRun?.tasks ?? (ran >= (shownResult?.evalTasks ?? 0) ? 'all' : ran);
    const userModel = shownRun ? shownRun.userModel : (shownResult?.userModel ?? null);
    // The person's own choice: a saved result names the model the engine picked, not that it picked it.
    const grader = shownRun ? shownRun.grader : againGrader(shownResult?.grader ?? null);
    const here = shownRun === null || shownRun.repo === repo;
    const sameAgent = here && listed.some((a) => a.name === agentName) ? agentName : agent;
    const entry = entries.find((e) => e.id === evalId) ?? null;
    const canRun = canRunAgain({
      entry,
      userModel,
      grader,
      here,
      sameAgent: sameAgent === agentName,
      running: running !== null,
      loginDown:
        status?.ok === true &&
        entry !== null &&
        loginBlocks(
          status.value.ggLogin,
          loginNeeds(entry, grader, listed.find((a) => a.name === agentName)?.type ?? null),
        ),
      tasks,
    });
    return (
      <RunCard
        key={shownRun ? shownRun.id : shownResult?.log}
        run={shownRun}
        result={shownResult}
        entry={entry}
        openRepo={repo}
        onAgain={
          canRun
            ? () => {
                startRun(evalId, agentName, tasks, userModel, grader);
              }
            : null
        }
        onMore={() => {
          const more = shownResult ? moreTasks(ran, shownResult.evalTasks) : null;
          setDraft((d) => ({
            tasks: more ?? d.tasks,
            customers: userModel === null ? d.customers : { ...d.customers, [evalId]: userModel },
            graders: { ...d.graders, [evalId]: grader ?? '' },
          }));
          compose({ agent: sameAgent, evalId });
        }}
        onOther={() => {
          compose({ agent: sameAgent, evalId: null });
        }}
      />
    );
  };

  return (
    <div className="app">
      <div className="titlebar-drag" aria-hidden="true" />
      <Sidebar
        section={section}
        onSection={(next) => {
          goTo(next);
        }}
        repo={repo}
        recent={recent}
        onPick={openRepo}
        onChoose={() => void chooseRepo()}
        agentCount={listed.length}
        runs={recentList}
        shown={shown}
        onOpenRun={(run) => {
          setShown(run);
          setSection('run');
        }}
        partnerOf={(log) => partnerOf(saved, log)}
        onCompare={(a, b) => {
          setPlace({ at: 'compare', a, b, back: { at: 'list' } });
          setSection('results');
        }}
        titleOf={(id) => entries.find((e) => e.id === id)?.title ?? id}
        status={status}
        checking={checking}
        onCheck={() => void checkStatus()}
        onPoll={checkQuietly}
        loginStopped={loginStopped}
        service={service}
        onRetryGgLogin={retryGgLogin}
      />

      <main className="content" ref={mainRef}>
        {gone !== null && (
          <div className="folder-gone" role="alert">
            <p>
              <strong>{folderName(gone)}</strong> isn't there any more, so it is off the recent
              folders. It may have been moved or deleted.
            </p>
            <button
              type="button"
              className="pill"
              onClick={() => {
                setGone(null);
              }}
            >
              OK
            </button>
          </div>
        )}
        {settingUp && (
          <div className="setting-up">
            <Loading>Setting up the engine. This happens once.</Loading>
          </div>
        )}
        {lost && !(section === 'run' && shown === null) && (
          <div className="login-stopped" role="status">
            <p>{lost.say}</p>
            <button
              type="button"
              className="pill"
              disabled={lost.recheck && checking}
              onClick={() => {
                if (lost.recheck) void checkStatus();
                else {
                  setGuideAsked(true);
                  compose({});
                }
              }}
            >
              {lost.recheck ? 'Check again' : 'What to do'}
            </button>
          </div>
        )}
        {section === 'run' && <section className="view run-view">{runScreen()}</section>}
        {section === 'evals' && (
          <EvalsView
            catalog={catalog}
            onReload={loadCatalog}
            onRun={(evalId) => {
              compose({ evalId });
            }}
            results={saved}
            agent={agent}
          />
        )}
        {section === 'agents' && (
          <AgentsView
            // What it holds is about one folder: saves under way, their errors.
            key={repo ?? ''}
            repo={repo}
            found={found}
            finding={finding}
            results={saved}
            resultsFailed={results && !results.ok ? results : null}
            catalog={entries}
            open={agentOpen}
            onOpen={setAgentOpen}
            onOpenPair={(name, evalId) => {
              setPlace({ at: 'pair', agent: name, evalId });
              setSection('results');
            }}
            onFindAgain={() => {
              if (repo) find(repo);
            }}
            onAdd={addAgents}
            onSuggest={(name) => {
              compose({ agent: name, evalId: null });
            }}
            onRun={(name) => {
              compose({ agent: name });
            }}
            onChoose={() => void chooseRepo()}
          />
        )}
        {section === 'results' && (
          <ResultsView
            key={repo ?? ''}
            repo={repo}
            results={results}
            agents={listed.map((a) => a.name)}
            catalog={entries}
            place={place}
            onPlace={setPlace}
            onReload={() => {
              if (repo) loadResults(repo);
            }}
            onChoose={() => void chooseRepo()}
            onSection={goTo}
            onCompose={(name, evalId) => {
              compose({ agent: name, evalId });
            }}
            onOpenRun={(log) => {
              setShown(shownFor(log, runs));
              setSection('run');
            }}
          />
        )}
      </main>
    </div>
  );
}
