import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  CatalogEntry,
  FindResult,
  Outcome,
  RunHow,
  RunResult,
  Status,
  SuggestResult,
  TaskCount,
} from '../shared/api';
import { goingOn, otherModelOf } from '../shared/other-model';
import { AgentsView } from './AgentsView';
import { Composer, type ComposerProps, type Draft } from './Composer';
import { lostText, readyFrom } from './cli-setup';
import { EvalsView } from './EvalsView';
import { askedFor, moreTasks } from './evals';
import type { FindReason } from './finding';
import { FirstScreen } from './first/FirstScreen';
import { runScreen as screenFor } from './first/moments';
import { folderName } from './format';
import { againGrader } from './grader';
import { partnerOf } from './history';
import { canGoAround } from './missing-key';
import { connectedAny } from './models';
import { advance, STARTING } from './progress';
import { AddHelpContext, useProposal } from './proposal';
import { type ResultsPlace, ResultsView } from './ResultsView';
import { RunCard } from './RunCard';
import {
  agentSetUpOn,
  backFrom,
  canRunAgain,
  choiceInFolder,
  ended,
  howAgain,
  modelsForMore,
  NEW_DRAFT,
  ranIn,
  recentRuns,
  type SessionRun,
  type ShownRun,
  shownAfter,
  shownFor,
  type Where,
} from './recent';
import { Sidebar } from './Sidebar';
import { type Adding, meant } from './saving';
import { lookOnReturn, statusLooks } from './status-look';
import { countsOf, MAX_TILES, nextTiles, resultCounts, total } from './task-tiles';
import { earlierTime, NOT_TIMED, timed } from './time-left';
import { api, failed, Loading } from './ui';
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

// Past this, the first call is taken to be uv installing the engine, and the window says so.
const SETUP_HINT_MS = 2000;

export function App() {
  const [section, setSection] = useState<Section>('run');
  // The run on the Run screen, or null for the composer.
  const [shown, setShown] = useState<ShownRun | null>(null);
  const [place, setPlace] = useState<ResultsPlace>({ at: 'list' });
  const [agentOpen, setAgentOpen] = useState<string | null>(null);
  const mainRef = useRef<HTMLElement>(null);
  // Each section opens at its top, but for one that the person is taken back to.
  const scrolled = useRef(0);
  /** Whether the person came to the Run screen to choose the agent's model. */
  const [toModel, setToModel] = useState(false);
  const toModelNow = useRef(toModel);
  toModelNow.current = toModel;
  const whereNow = useRef<Where>({ section, shown });
  whereNow.current = { section, shown };
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the section or what it shows changes.
  useEffect(() => {
    // The Run screen goes to the agent's model by itself.
    if (!toModelNow.current) mainRef.current?.scrollTo({ top: scrolled.current });
    scrolled.current = 0;
  }, [section, shown, place, agentOpen]);
  const [status, setStatus] = useState<Outcome<Status> | null>(null);
  const [checking, setChecking] = useState(false);
  const [catalog, setCatalog] = useState<Outcome<CatalogEntry[]> | null>(null);
  const [recent, setRecent] = useState<string[]>([]);
  const [starting, setStarting] = useState(true);
  const [repo, setRepo] = useState<string | null>(null);
  const [found, setFound] = useState<Outcome<FindResult> | null>(null);
  // Why the agents are being looked for, or null when they aren't.
  const [finding, setFinding] = useState<FindReason | null>(null);
  const finds = useRef(0);
  const [choice, setChoice] = useState<RunChoice>({ agent: null, evalId: null });
  const [draft, setDraft] = useState<Draft>(NEW_DRAFT);
  const [suggestions, setSuggestions] = useState<Record<string, Outcome<SuggestResult>>>({});
  const [asking, setAsking] = useState<Record<string, true>>({});
  const askingNow = useRef(new Set<string>());
  const [settingUp, setSettingUp] = useState(false);
  // A folder chosen from Open Recent that is no longer there, and so was taken off the list.
  const [gone, setGone] = useState<string | null>(null);
  const [runs, setRuns] = useState<SessionRun[]>([]);
  // Whether the Run screen of the open folder is the one with every choice, whatever its runs.
  const [every, setEvery] = useState(false);
  const firstNow = useRef(true);
  // The folder whose first screen the person is on.
  const firstUp = useRef<string | null>(null);
  const [adding, setAdding] = useState<Adding | null>(null);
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
            const tiles = few ? nextTiles(r.tiles, countsOf(progress)) : [];
            return { ...r, progress, tiles, timing: timed(r.timing, event, Date.now()) };
          }),
        );
      }),
    [],
  );

  const catalogNow = useRef(catalog);
  catalogNow.current = catalog;
  const loadCatalog = useCallback(() => {
    setCatalog(null);
    void api.catalog().then(setCatalog);
  }, []);
  // About the repository that is open, as a CLI in it isn't the person's own.
  const [look] = useState(() =>
    statusLooks(
      (folder) => api.status(folder).catch(failed),
      (outcome) => {
        setStatus(outcome);
        // An engine that answers again has a catalog to read again.
        const known = catalogNow.current;
        if (outcome.ok && known && !known.ok) loadCatalog();
      },
    ),
  );
  /** A quiet check doesn't say it is checking, for the looks the app takes by itself. */
  const checkStatus = (quiet = false): Promise<void> => {
    if (!quiet) setChecking(true);
    return look(openFolder.current).finally(() => {
      if (!quiet) setChecking(false);
    });
  };
  const checkQuietly = () => checkStatus(true);
  /** After something was added or removed: what is being asked for now is from before. */
  const checkChanged = () => look(openFolder.current, true);
  const ready = readyFrom(status);

  // Claude Code and Codex going away after one was ready is said where the person is, until one is ready again.
  const [clisLost, setClisLost] = useState(false);
  // Asked for from the bar: the Run card then shows the guide whatever the run needs.
  const [guideAsked, setGuideAsked] = useState(false);
  const wasReady = useRef(false);
  useEffect(() => {
    if (ready === null) return;
    if (ready) {
      setClisLost(false);
      setGuideAsked(false);
    } else if (wasReady.current) setClisLost(true);
    wasReady.current = ready;
  }, [ready]);
  const lost =
    clisLost && status ? lostText(status, status.ok && connectedAny(status.value)) : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: checkStatus reads what it needs through refs.
  useEffect(() => lookOnReturn(window, () => void checkStatus(true)), []);

  const find = useCallback((folder: string, why: FindReason) => {
    finds.current += 1;
    const mine = finds.current;
    setFinding(why);
    void api.find(folder).then((outcome) => {
      // A find that was stopped because the person left the repository says nothing about it, nor does one from before
      // the last change to gg-eval.yaml.
      if (openFolder.current !== folder || finds.current !== mine || stopped(outcome)) return;
      setFound(outcome);
      setFinding(null);
    });
  }, []);

  // The last answer stays up while the runs are read again, so the sidebar doesn't empty and fill.
  const loadResults = useCallback((folder: string) => {
    void api.results(folder).then((outcome) => {
      if (openFolder.current === folder && !stopped(outcome)) setResults(outcome);
    });
  }, []);

  /** Leaves the folder that is open for another, or for none. */
  const leaveFor = useCallback((folder: string | null) => {
    const left = openFolder.current;
    if (left !== null && left !== folder) void api.leaveRepo(left);
    openFolder.current = folder;
    setRepo(folder);
    setFound(null);
    setResults(null);
    setShown(null);
    setPlace({ at: 'list' });
    setAgentOpen(null);
    setGone(null);
    if (left !== folder) setAdding(null);
    return left;
  }, []);

  const openRepo = useCallback(
    (folder: string) => {
      const first = firstNow.current;
      const left = leaveFor(folder);
      const now = choiceInFolder(left, folder, choiceNow.current, draftNow.current, first);
      setChoice(now.choice);
      setDraft(now.draft);
      if (left !== folder && now.choice.evalId === null) setEvery(false);
      if (left !== folder) void look(folder);
      find(folder, 'open');
      loadResults(folder);
    },
    [find, leaveFor, loadResults, look],
  );

  /** Back to the first screen. */
  const closeRepo = () => {
    if (openFolder.current === null) return;
    leaveFor(null);
    setFinding(null);
    setChoice({ agent: null, evalId: null });
    setDraft(NEW_DRAFT);
    setEvery(false);
    setSection('run');
    void look(null);
  };

  const forgetRepo = async (folder: string) => {
    setRecent(await api.forgetRepo(folder));
    if (openFolder.current === folder) closeRepo();
  };

  useEffect(() => {
    let answered = false;
    const hint = setTimeout(() => {
      if (!answered) setSettingUp(true);
    }, SETUP_HINT_MS);
    // The first engine call may set the engine up, so the others wait for it rather than each waiting on uv.
    void api.recentRepos().then((list) => {
      const folder = list[0] ?? null;
      // Known from here on to be the one that is open, which openRepo doesn't ask about again.
      openFolder.current = folder;
      return look(folder).then(() => {
        answered = true;
        clearTimeout(hint);
        setSettingUp(false);
        void api.catalog().then(setCatalog);
        setRecent(list);
        setStarting(false);
        // Unless another was opened meanwhile.
        if (folder !== null && openFolder.current === folder) openRepo(folder);
      });
    });
    return () => {
      clearTimeout(hint);
    };
  }, [openRepo, look]);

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
  const saved = results?.ok ? results.value : [];
  const shownRun = shown && 'id' in shown ? (runs.find((r) => r.id === shown.id) ?? null) : null;
  const shownResult = shownRun
    ? shownRun.outcome?.ok
      ? shownRun.outcome.value
      : null
    : shown && 'log' in shown
      ? (saved.find((r) => r.log === shown.log) ?? null)
      : null;
  const composing = section === 'run' && shownRun === null && shownResult === null;
  const of = {
    ...{ repo, results, listed: listed.length, every, ranHere: ranIn(runs, repo) },
    chosen: (catalog?.ok && catalog.value.find((e) => e.id === choice.evalId)) || null,
  };
  const screen = screenFor({ ...of, up: composing && repo !== null && firstUp.current === repo });
  firstUp.current = composing && screen === 'first' ? repo : null;
  firstNow.current = screenFor({ ...of, up: false }) !== 'every';
  // Once it was up, it stays, whatever is chosen on it.
  useEffect(() => {
    if (screen === 'every') setEvery(true);
  }, [screen]);

  const startRun = (
    evalId: string,
    agentName: string,
    tasks: TaskCount,
    userModel: string | null,
    grader: string | null,
    how: RunHow,
  ) => {
    if (!repo || running) return;
    const id = nextRunId++;
    const all = entries.find((e) => e.id === evalId)?.tasks ?? 0;
    const count = tasks === 'all' ? all : tasks;
    const entry: SessionRun = {
      id,
      evalId,
      agent: agentName,
      agentModel: agentSetUpOn(listed.find((a) => a.name === agentName) ?? null, how),
      agentId: listed.find((a) => a.name === agentName)?.id ?? null,
      tasks,
      userModel,
      grader,
      how,
      repo,
      startedAt: Date.now(),
      finishedAt: null,
      outcome: null,
      progress: STARTING,
      tiles: [],
      timing: NOT_TIMED,
      expected: earlierTime(saved, evalId, agentName, count, goingOn(how))?.seconds ?? null,
    };
    const before = { ...whereNow.current, top: mainRef.current?.scrollTop ?? 0 };
    setRuns((list) => [entry, ...list]);
    setShown({ id });
    setSection('run');
    void api
      .run(repo, evalId, agentName, tasks, userModel, grader, how)
      .catch(failed)
      .then((outcome) => {
        setRuns((list) => ended(list, id, outcome, Date.now()));
        if (!outcome.ok && outcome.reason === 'declined') {
          const back = backFrom(whereNow.current, id, before);
          if (back === whereNow.current) return;
          scrolled.current =
            whereNow.current.section === 'run' ? before.top : (mainRef.current?.scrollTop ?? 0);
          setShown(back.shown);
          setSection(back.section);
          return;
        }
        if (outcome.ok && openFolder.current === repo) loadResults(repo);
        // A run that failed may have failed for a sign-in that expired.
        if (!outcome.ok) void checkStatus(true);
      });
  };

  const addAgents = async (names: string[]) => {
    if (!repo) return null;
    const mine: Adding = { names, outcome: null };
    setAdding(mine);
    const outcome = await api
      .add(repo, meant(names, found?.ok ? found.value.found : []))
      .catch(failed);
    // Unless another was begun, or another folder opened.
    setAdding((now) => (now === mine ? { names, outcome } : now));
    if (openFolder.current === repo) {
      if (outcome.ok) find(repo, 'saved');
      // The engine may have refused as the list is from before a change.
      else if (outcome.reason === 'engine') find(repo, 'again');
    }
    return outcome;
  };

  const removeAgent = async (name: string) => {
    if (!repo) return null;
    const outcome = await api.remove(repo, [name]).catch(failed);
    if (outcome.ok && openFolder.current === repo) {
      setAdding(null);
      // Off the list at once, and among those found once they are looked for again.
      setFound((f) =>
        f?.ok
          ? { ...f, value: { ...f.value, listed: f.value.listed.filter((a) => a.name !== name) } }
          : f,
      );
      find(repo, 'removed');
    }
    return outcome;
  };

  const addHelp = useProposal(repo, status, finding !== null, {
    onSaved: (folder, names, typed) => {
      if (openFolder.current !== folder) return;
      setAdding({ names, outcome: { ok: true, value: null }, typed });
      find(folder, 'saved');
    },
    onFailed: () => void checkStatus(true),
  });

  const suggest = (agentName: string, again: boolean, model: string | null) => {
    if (!repo) return;
    const key = suggestKey(repo, agentName);
    if (askingNow.current.has(key)) return;
    askingNow.current.add(key);
    setAsking((all) => ({ ...all, [key]: true }));
    void api
      .suggest(repo, agentName, again, model)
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
  const recentList = recentRuns(runs, saved);

  /**
   * To the Run screen, with what is already decided filled in. It is the one with every choice, as the first has no place
   * for most of them, unless `all` is false.
   */
  const compose = (next: Partial<RunChoice>, all = true) => {
    setToModel(false);
    if (all) setEvery(true);
    setChoice((c) => ({ ...c, ...next }));
    setShown(null);
    setSection('run');
  };

  const goTo = (next: Section) => {
    setToModel(false);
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
          if (list.includes(folder)) openRepo(folder);
          else setGone(folder);
        });
      },
      recentChanged: () => {
        void api.recentRepos().then(setRecent);
      },
      closeFolder: closeRepo,
      show: goTo,
      start: () => startNow.current?.(),
      cancel: () => void api.cancelRun(),
    },
  );

  /** A run in its card, the same on the Run screen and in Results. */
  const runCard = (shownRun: SessionRun | null, shownResult: RunResult | null) => {
    const evalId = shownRun?.evalId ?? shownResult?.evalId;
    const agentName = shownRun?.agent ?? shownResult?.agent;
    if (evalId === undefined || agentName === undefined) return null;
    const ran = shownResult ? total(resultCounts(shownResult, shownRun?.progress.done)) : 0;
    const tasks = shownRun?.tasks ?? (shownResult ? askedFor(shownResult, ran) : 'all');
    const userModel = shownRun ? shownRun.userModel : (shownResult?.userModel ?? null);
    const entry = entries.find((e) => e.id === evalId) ?? null;
    // The person's own choice: a saved result names the model the engine picked, not that it picked it.
    const grader = shownRun
      ? shownRun.grader
      : entry?.couldLookAdversarial
        ? (shownResult?.grader ?? null)
        : againGrader(shownResult?.grader ?? null);
    // The exact one that ran, for an agent whose model is chosen for each run.
    const listedAgent = listed.find((a) => a.name === agentName) ?? null;
    const opens = listedAgent?.type === 'claude-code' && listedAgent.model === null;
    const how: RunHow = shownRun
      ? howAgain(shownRun, listed)
      : {
          agentOn: shownResult?.agentOn ?? null,
          agentModel: shownResult
            ? (otherModelOf(shownResult) ?? (opens ? shownResult.agentModel : null))
            : null,
          runOn: shownResult?.runOn ?? null,
          agentChecked: false,
        };
    const here = shownRun === null || shownRun.repo === repo;
    const sameAgent = here && listed.some((a) => a.name === agentName) ? agentName : agent;
    const canRun = canRunAgain({
      entry,
      userModel,
      grader,
      here,
      sameAgent: sameAgent === agentName,
      running: running !== null,
      clis: status?.ok ? status.value.clis : null,
      agentType: listedAgent?.type ?? null,
      tasks,
      how,
    });
    /** The Run screen as this run was, with this many tasks. */
    const composeAgain = (count: TaskCount | null) => {
      setDraft((d) => ({
        ...d,
        tasks: count ?? d.tasks,
        customers: userModel === null ? d.customers : { ...d.customers, [evalId]: userModel },
        graders: { ...d.graders, [evalId]: grader ?? '' },
        runsOn: how.runOn === null ? d.runsOn : { ...d.runsOn, [evalId]: how.runOn },
        agentsOn: how.agentOn === null ? d.agentsOn : { ...d.agentsOn, [agentName]: how.agentOn },
        agentModels: modelsForMore(
          d.agentModels,
          here ? listedAgent : null,
          (shownResult && (otherModelOf(shownResult) ?? shownResult.agentModel)) ??
            how.agentModel ??
            null,
        ),
      }));
      compose({ agent: sameAgent, evalId });
    };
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
                startRun(evalId, agentName, tasks, userModel, grader, how);
              }
            : null
        }
        onMore={() => {
          composeAgain(shownResult ? moreTasks(ran, shownResult.evalTasks) : null);
        }}
        onModel={
          here && entry?.cantRun === null && listedAgent && canGoAround(listedAgent)
            ? () => {
                composeAgain(tasks === 0 ? null : tasks);
                setToModel(true);
              }
            : null
        }
        onOther={() => {
          compose({ agent: sameAgent, evalId: null });
        }}
        onAsk={
          here && listedAgent
            ? () => {
                setAgentOpen(agentName);
                setSection('agents');
              }
            : null
        }
      />
    );
  };

  const runScreen = () => {
    if (shownRun === null && shownResult === null) {
      const props: ComposerProps = {
        starting,
        repo,
        recent,
        onOpenRepo: openRepo,
        onChooseRepo: () => void chooseRepo(),
        found,
        finding,
        onFindAgain: () => {
          if (repo) find(repo, 'again');
        },
        onAdd: addAgents,
        onAgents: () => {
          goTo('agents');
        },
        agents: listed.map((a) => ({
          name: a.name,
          id: a.id ?? null,
          hint: a.about ?? a.file ?? a.type,
          type: a.type,
          model: a.model,
          missingKey: a.missingKey,
          runs: a.runs,
        })),
        catalog,
        onReloadCatalog: loadCatalog,
        choice: { agent, evalId: choice.evalId },
        onChoice: (next) => {
          setChoice((c) => ({ ...c, ...next }));
        },
        draft,
        onDraft: (next) => {
          setDraft((d) => ({ ...d, ...next }));
        },
        results: saved,
        suggestions: repo && agent ? (suggestions[suggestKey(repo, agent)] ?? null) : null,
        asking: repo !== null && agent !== null && asking[suggestKey(repo, agent)] === true,
        onSuggest: suggest,
        status,
        checking,
        onCheck: () => void checkStatus(),
        onPoll: checkQuietly,
        onConnected: checkChanged,
        guideAsked,
        onGuideAsked: setGuideAsked,
        toModel,
        onAtModel: () => {
          setToModel(false);
        },
        running: running !== null,
        onShowRunning: () => {
          if (running) setShown({ id: running.id });
        },
        onStart: startRun,
        onCanStart,
      };
      if (screen === 'every') return <Composer {...props} />;
      return (
        <FirstScreen
          key={repo ?? ''}
          {...props}
          starting={starting || screen === 'wait'}
          // One not saved yet too, which the other screen has no place for.
          choice={choice}
          adding={adding}
          onEveryChoice={(name, evalId) => {
            compose({ agent: name, evalId });
          }}
        />
      );
    }
    return runCard(shownRun, shownResult);
  };

  const page = (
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
        onForget={(folder) => void forgetRepo(folder)}
        onClose={closeRepo}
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
        onConnected={checkChanged}
      />

      <main className="content" ref={mainRef}>
        {gone !== null && (
          <div className="folder-gone" role="alert">
            <p>
              <strong>{folderName(gone)}</strong>
              {" isn't there any more. It may have been moved or deleted."}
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
            <Loading>Setting up gg-eval. This only happens once.</Loading>
          </div>
        )}
        {lost && !(section === 'run' && shown === null) && (
          <div className="clis-lost" role="status">
            <p>{lost.say}</p>
            <button
              type="button"
              className="pill"
              disabled={lost.recheck && checking}
              onClick={() => {
                if (lost.recheck) void checkStatus();
                else {
                  setGuideAsked(true);
                  compose({}, false);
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
              // Until there is an agent, the first screen has the next step.
              compose({ evalId }, listed.length > 0);
            }}
            results={saved}
            agent={agent}
            status={status?.ok ? status.value : null}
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
            onOpenPair={(name, evalId, onModel) => {
              setPlace({ at: 'pair', agent: name, evalId, onModel });
              setSection('results');
            }}
            onFindAgain={() => {
              if (repo) find(repo, 'again');
            }}
            onAdd={addAgents}
            onRemove={removeAgent}
            onSuggest={(name) => {
              compose({ agent: name, evalId: null });
            }}
            onRun={(name) => {
              compose({ agent: name }, false);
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
            onCompose={(name, evalId, onModel) => {
              if (listed.find((a) => a.name === name)?.type !== 'claude-code')
                setDraft((d) => ({
                  ...d,
                  agentModels: { ...d.agentModels, [name]: onModel ?? '' },
                }));
              compose({ agent: name, evalId });
            }}
            onOpenRun={(log) => {
              setShown(shownFor(log, runs));
              setSection('run');
            }}
            runCard={(result) => {
              const here = shownFor(result.log, runs);
              return runCard(
                'id' in here ? (runs.find((r) => r.id === here.id) ?? null) : null,
                result,
              );
            }}
          />
        )}
      </main>
    </div>
  );
  return <AddHelpContext value={addHelp}>{page}</AddHelpContext>;
}
