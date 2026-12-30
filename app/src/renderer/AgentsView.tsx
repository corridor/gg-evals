import { useEffect, useRef, useState } from 'react';
import type { CatalogEntry, FindResult, FoundAgent, Outcome, RunResult } from '../shared/api';
import { AddHelp, MissingAgent } from './AddHelp';
import { AgentGroups, AgentWhere } from './AgentGroups';
import { Looking, NoAgents } from './AgentSetup';
import { agentGroups, foundText, toSaveAll } from './agent-groups';
import { kindName } from './evals';
import { canSave, type FindReason, refreshText } from './finding';
import { failedToo, folderName, listOf, percentText, share } from './format';
import { RangeKey } from './HowItWorks';
import {
  type CanRun,
  canRun,
  frameworkName,
  noScoreShort,
  type Pair,
  pairKey,
  pairsOf,
} from './history';
import { ArrowIcon, CheckIcon, CloseIcon, FrameworkIcon, KindIcon } from './icons';
import { NothingSure, nothingSure } from './NothingSure';
import { PairRow } from './PairRow';
import { at, band, comparable } from './published';
import { finished, forgotten, NOT_SAVING, type Saving, started, toSend } from './saving';
import { TryAgent } from './TryAgent';
import { api, BackButton, Failure, Loading, Message, Whole } from './ui';

interface Props {
  repo: string | null;
  found: Outcome<FindResult> | null;
  finding: FindReason | null;
  results: RunResult[];
  /** The repository's runs couldn't be read: not the same as none. */
  resultsFailed: Extract<Outcome<never>, { ok: false }> | null;
  catalog: CatalogEntry[];
  /** The agent whose page is open, or null for all of them. */
  open: string | null;
  onOpen: (name: string | null) => void;
  onFindAgain: () => void;
  onAdd: (names: string[]) => Promise<Outcome<null> | null>;
  onRemove: (name: string) => Promise<Outcome<null> | null>;
  onSuggest: (name: string) => void;
  onRun: (name: string) => void;
  onChoose: () => void;
  onOpenPair: (agent: string, evalId: string, onModel: string | null) => void;
}

export function AgentsView(props: Props) {
  const { repo, found, finding, open } = props;
  // Kept by name, so saves started one after another each stay saving until their own answer.
  const [saving, setSaving] = useState<Saving>(NOT_SAVING);
  const [addError, setAddError] = useState<Outcome<null> | null>(null);
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  // The agent that its page asks about removing.
  const [removing, setRemoving] = useState<string | null>(null);
  const listedNames = found?.ok ? found.value.listed.map((a) => a.name) : [];
  const add = async (names: string[]) => {
    const send = toSend(names, saving, listedNames);
    if (send.length === 0) return;
    setSaving((s) => started(s, send));
    setAddError(null);
    const outcome = await props.onAdd(send);
    setSaving((s) => finished(s, send, outcome?.ok === true));
    if (outcome && !outcome.ok) setAddError(outcome);
  };
  const adding = saving.pending;

  if (!repo) {
    return (
      <section className="view">
        <header className="page-head">
          <h1 className="title">Agents</h1>
        </header>
        <div className="sheet empty">
          <h2>Where is your agents&apos; code?</h2>
          <p>
            Choose your repository&apos;s folder. gg-eval looks through it for agents it can run,
            and only reads files.
          </p>
          <button type="button" className="go" onClick={props.onChoose}>
            Choose folder…
          </button>
        </div>
      </section>
    );
  }

  const result = found?.ok ? found.value : null;
  const all = result ? [...result.found, ...result.listed] : [];
  const pairs = pairsOf(props.results);
  const opened = open ? all.find((a) => a.name === open) : undefined;
  // One saved here counts as saved before the find that lists it has answered.
  const isSaved = (a: FoundAgent) =>
    (result?.listed.some((l) => l.name === a.name) ?? false) || saving.done.includes(a.name);
  const unsaved = result ? result.found.filter((a) => !isSaved(a)) : [];
  const unsure = result !== null && unsaved.length === all.length && nothingSure(result);
  const groups = agentGroups(unsaved, folderName(repo), all);
  const toSave = toSaveAll(groups, toggled);

  if (opened) {
    return (
      <AgentPage
        {...props}
        agent={opened}
        saved={isSaved(opened)}
        pairs={pairs.filter((p) => p.agent === opened.name)}
        adding={adding.includes(opened.name)}
        onSave={() => void add([opened.name])}
        onAskRemove={() => {
          setRemoving(opened.name);
        }}
        addError={addError}
        removing={removing === opened.name}
        onKeep={() => {
          setRemoving(null);
        }}
        onRemove={async (name) => {
          const outcome = await props.onRemove(name);
          if (outcome?.ok) {
            setSaving((s) => forgotten(s, name));
            setRemoving(null);
            props.onOpen(null);
          }
          return outcome;
        }}
      />
    );
  }

  return (
    <section className="view agents-view">
      <header className="page-head">
        <div>
          <h1 className="title">Agents</h1>
          <p role="status">
            {result && finding ? refreshText(finding) : folderName(repo)}
            {result && !finding && (
              <Whole>
                {`, ${String(result.listed.length + result.found.length - unsaved.length)} saved in gg-eval.yaml${unsaved.length > 0 ? `, ${foundText(unsaved)}` : ''}`}
              </Whole>
            )}
          </p>
        </div>
        <button
          type="button"
          className="pill"
          onClick={() => {
            setAddError(null);
            props.onFindAgain();
          }}
          disabled={finding !== null}
        >
          Find again
        </button>
      </header>
      {finding && !result && (
        <Loading>
          <Looking key={repo}>Looking through the repository…</Looking>
        </Loading>
      )}
      {!finding && found && !found.ok && <Failure outcome={found} />}
      {addError && !addError.ok && <Failure outcome={addError} />}

      {result && (
        <>
          {unsure && (
            <div className="sheet empty nothing-sure">
              <NothingSure repo={repo} help={result.help} />
            </div>
          )}

          {unsaved.length > 0 && (
            <section className="agent-group found" aria-label="Found, not saved">
              <div className="agent-group-head">
                <div>
                  <h2>Found in {folderName(repo)}, not saved yet</h2>
                  <p>Saving writes them to gg-eval.yaml, so evals can run them.</p>
                </div>
                {toSave.length > 0 && (
                  <button
                    type="button"
                    className={unsure ? 'pill' : 'go'}
                    disabled={!canSave(finding) || toSave.every((a) => adding.includes(a.name))}
                    onClick={() => void add(toSave.map((a) => a.name))}
                  >
                    {toSave.every((a) => adding.includes(a.name))
                      ? 'Saving…'
                      : toSave.length === 1
                        ? `Save ${unsaved.length === 1 ? 'it' : (toSave[0]?.name ?? '')}`
                        : `Save all ${String(toSave.length)}`}
                  </button>
                )}
              </div>
              <AgentGroups
                groups={groups}
                toggled={toggled}
                onToggle={(key, now) => {
                  setToggled((t) => ({ ...t, [key]: now }));
                }}
              >
                {(agents) => (
                  <ul className="agent-cards">
                    {agents.map((a) => (
                      <AgentCard
                        key={a.name}
                        {...props}
                        agent={a}
                        saved={false}
                        pairs={pairs.filter((p) => p.agent === a.name)}
                        adding={adding.includes(a.name)}
                        onSave={() => void add([a.name])}
                        onAskRemove={() => {}}
                      />
                    ))}
                  </ul>
                )}
              </AgentGroups>
            </section>
          )}

          {all.length > unsaved.length && (
            <section className="agent-group" aria-label="Saved">
              {unsaved.length > 0 && (
                <div className="agent-group-head">
                  <h2>Saved in gg-eval.yaml</h2>
                </div>
              )}
              <ul className="agent-cards">
                {[...result.listed, ...result.found.filter(isSaved)].map((a) => (
                  <AgentCard
                    key={a.name}
                    {...props}
                    agent={a}
                    saved
                    pairs={pairs.filter((p) => p.agent === a.name)}
                    adding={false}
                    onSave={() => {}}
                    onAskRemove={() => {
                      setRemoving(a.name);
                      props.onOpen(a.name);
                    }}
                  />
                ))}
              </ul>
            </section>
          )}

          {all.length === 0 && (
            <div className="sheet empty">
              <AddHelp repo={repo} help={result.help} onChoose={props.onChoose}>
                <NoAgents name={folderName(repo)} />
              </AddHelp>
            </div>
          )}

          <OutOfReach result={result} />
          {all.length > 0 && !unsure && <MissingAgent repo={repo} help={result.help} />}
        </>
      )}
    </section>
  );
}

interface CardProps extends Props {
  agent: FoundAgent;
  saved: boolean;
  pairs: Pair[];
  adding: boolean;
  onSave: () => void;
  /** Asks whether to take a saved one out of gg-eval.yaml. */
  onAskRemove: () => void;
}

const MAX_SCORES = 4;

/** One agent: how it is built and where, whether it is saved, what it can run, and its newest scores. */
function AgentCard(props: CardProps) {
  const { agent, saved, catalog, adding } = props;
  // Its page has those on another model than its own too, with what that means.
  const pairs = props.pairs.filter((p) => p.onModel === null);
  const titleOf = (id: string) => catalog.find((e) => e.id === id)?.title ?? id;
  return (
    <li className={`agent-card${saved ? '' : ' unsaved'}`}>
      <div className="agent-card-top">
        <span className="framework-tile" aria-hidden="true">
          <FrameworkIcon type={agent.type} />
        </span>
        <div className="agent-card-name">
          <h3>
            {/* The whole card opens the agent's page: the button's ::after covers it, under the card's own buttons. */}
            <button
              type="button"
              className="agent-card-open"
              title={agent.name}
              onClick={() => {
                props.onOpen(agent.name);
              }}
            >
              {agent.name}
            </button>
          </h3>
          <p>
            <AgentWhere agent={agent} saved={saved} />
          </p>
        </div>
        {saved ? (
          <span className="saved-mark">
            <CheckIcon />
            Saved
          </span>
        ) : (
          <button
            type="button"
            className="pill on-card"
            disabled={adding || !canSave(props.finding)}
            onClick={props.onSave}
          >
            {adding ? 'Saving…' : 'Save'}
          </button>
        )}
      </div>

      <Abilities list={canRun(agent, props.results, catalog)} />

      <div className="agent-scores">
        {props.resultsFailed ? (
          <p className="muted">Its runs couldn&apos;t be read</p>
        ) : pairs.length === 0 ? (
          <p className="muted">
            {props.pairs.length > 0 ? 'No runs on its own model yet' : 'No runs yet'}
          </p>
        ) : (
          <ul>
            {pairs.slice(0, MAX_SCORES).map((p) => {
              const [newest] = p.runs;
              const s = newest ? share(newest) : null;
              return (
                <li key={p.evalId} title={newest && s === null ? noScoreShort(newest) : undefined}>
                  <span className="agent-score-eval">{titleOf(p.evalId)}</span>
                  <span className="agent-score-line" aria-hidden="true">
                    {newest?.likely && (
                      <span className="agent-score-band" style={band(newest.likely)} />
                    )}
                    {s !== null && <span className="agent-score-mark" style={{ left: at(s) }} />}
                  </span>
                  <span className="agent-score-value">
                    {newest ? percentText(newest, false) : 'no score'}
                    {newest && failedToo(newest) && (
                      <span className="agent-score-failed">{failedToo(newest)}</span>
                    )}
                  </span>
                </li>
              );
            })}
            {pairs.length > MAX_SCORES && (
              <li className="muted">and {pairs.length - MAX_SCORES} more</li>
            )}
          </ul>
        )}
      </div>

      {saved && (
        <div className="agent-card-foot">
          <button
            type="button"
            className="text-button on-card"
            aria-label={`Remove ${agent.name} from gg-eval.yaml`}
            onClick={props.onAskRemove}
          >
            Remove…
          </button>
          <button
            type="button"
            className="run-it on-card"
            onClick={() => {
              props.onRun(agent.name);
            }}
          >
            Run an eval
            <ArrowIcon />
          </button>
        </div>
      )}
    </li>
  );
}

const MARK: Record<CanRun['ability'], string> = { yes: 'can', no: "can't", maybe: 'maybe' };

function Abilities({ list, long = false }: { list: CanRun[]; long?: boolean }) {
  return (
    <ul className={`abilities${long ? ' long' : ''}`} aria-label="What it can run">
      {list.map((c) => (
        <li key={c.kind} className={`ability ${c.ability}`} title={`${kindName(c.kind)}: ${c.why}`}>
          <KindIcon kind={c.kind} />
          <span className="ability-kind">{kindName(c.kind)}</span>
          <span className="ability-mark">
            {c.ability === 'yes' ? <CheckIcon /> : c.ability === 'no' ? <CloseIcon /> : '?'}
            <span className="visually-hidden">{MARK[c.ability]}</span>
          </span>
          {long && <span className="ability-why">{c.why}</span>}
        </li>
      ))}
    </ul>
  );
}

/** One agent's page: what it is, what it can run, and every eval it has run, each opening its history. */
function AgentPage(
  props: CardProps & {
    addError: Outcome<null> | null;
    /** Whether it asks about removing the agent. */
    removing: boolean;
    onKeep: () => void;
  },
) {
  const { agent, saved, pairs, catalog, adding } = props;
  return (
    <section className="view run-view agent-page">
      <BackButton
        label="All agents"
        onBack={() => {
          props.onOpen(null);
        }}
      />
      <header className="agent-head">
        <span className="framework-tile large" aria-hidden="true">
          <FrameworkIcon type={agent.type} />
        </span>
        <div>
          <h1 className="title">{agent.name}</h1>
          <p>
            <span className="chip">{frameworkName(agent.type)}</span>
            <AgentWhere agent={agent} saved={saved} named />
          </p>
        </div>
      </header>
      {props.addError && !props.addError.ok && <Failure outcome={props.addError} />}

      <div className="agent-actions">
        {saved ? (
          <>
            <button
              type="button"
              className="go"
              onClick={() => {
                props.onRun(agent.name);
              }}
            >
              Run an eval
              <ArrowIcon />
            </button>
            <button
              type="button"
              className="pill"
              onClick={() => {
                props.onSuggest(agent.name);
              }}
            >
              Suggest evals
            </button>
            <button
              type="button"
              className="text-button"
              aria-expanded={props.removing}
              onClick={props.onAskRemove}
            >
              Remove from gg-eval.yaml…
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              className="go"
              disabled={adding || !canSave(props.finding)}
              onClick={props.onSave}
            >
              {adding ? 'Saving…' : 'Save to gg-eval.yaml'}
            </button>
            <span className="muted">Save it to run evals on it.</span>
          </>
        )}
      </div>

      {saved && props.removing && (
        <RemoveAgent
          repo={props.repo ?? ''}
          name={agent.name}
          byHand={agent.byHand === undefined ? [] : agent.byHand}
          onRemove={props.onRemove}
          onKeep={props.onKeep}
        />
      )}

      {saved && props.repo && (
        <TryAgent key={`${props.repo}\n${agent.name}`} repo={props.repo} agent={agent} />
      )}

      <h2 className="page-section">What it can run</h2>
      <Abilities list={canRun(agent, props.results, catalog)} long />

      <h2 className="page-section">Its results</h2>
      {props.resultsFailed ? (
        <Failure outcome={props.resultsFailed} />
      ) : pairs.length === 0 ? (
        <div className="sheet empty small">
          <p>No runs yet.</p>
        </div>
      ) : (
        <>
          <RangeKey before />
          <ul className="sheet pair-rows">
            {pairs.map((p) => {
              const entry = catalog.find((e) => e.id === p.evalId);
              return (
                <li key={pairKey(p.agent, p.evalId, p.onModel)}>
                  <PairRow
                    pair={p}
                    name={entry?.title ?? p.evalId}
                    published={comparable(entry)}
                    onOpen={() => {
                      props.onOpenPair(agent.name, p.evalId, p.onModel);
                    }}
                  />
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}

/** What it takes to have a removed agent back. */
const afterRemoval = (byHand: string[] | null): string => {
  if (byHand === null)
    return "gg-eval doesn't find this one by itself, so to have it back you would write its lines there again.";
  if (byHand.length === 0) return 'You can save it again.';
  return `You can save it again, but what its lines say for ${listOf(byHand, 'and')} is lost.`;
};

/** Asks before it takes an agent out of gg-eval.yaml. The person can open the file to copy or remove the lines. */
export function RemoveAgent({
  repo,
  name,
  byHand,
  onRemove,
  onKeep,
}: {
  repo: string;
  name: string;
  /** As in FoundAgent. */
  byHand: string[] | null;
  onRemove: Props['onRemove'];
  onKeep: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Outcome<null> | null>(null);
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    first.current?.focus();
  }, []);
  return (
    <section className="remove-agent" aria-label={`Remove ${name}`}>
      <p>
        <strong>Remove {name} from gg-eval.yaml?</strong> Its lines there go, with any comments in
        them. Its code and its results stay. {afterRemoval(byHand)}
      </p>
      {problem && !problem.ok && <Failure outcome={problem} />}
      <div className="agent-actions">
        <button
          ref={first}
          type="button"
          className="pill"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setProblem(null);
            void onRemove(name).then((outcome) => {
              // Once it is removed, this is gone.
              if (outcome?.ok) return;
              setBusy(false);
              setProblem(outcome);
            });
          }}
        >
          {busy ? 'Removing…' : 'Remove'}
        </button>
        {(problem !== null || byHand === null || byHand.length > 0) && (
          <button type="button" className="pill" onClick={() => void api.openAgentsFile(repo)}>
            Open gg-eval.yaml
          </button>
        )}
        <button type="button" className="text-button" disabled={busy} onClick={onKeep}>
          Keep it
        </button>
      </div>
    </section>
  );
}

function OutOfReach({ result }: { result: FindResult }) {
  return (
    <>
      {result.outOfReach.length > 0 && (
        <section className="agent-group" aria-label="Out of reach">
          <div className="agent-group-head">
            <div>
              <h2>Code that builds an agent gg-eval can&apos;t run as it is</h2>
              <p>
                To run one, write a function that takes no arguments and returns the agent, then
                find again.
              </p>
            </div>
          </div>
          <ul className="sheet reach-list">
            {result.outOfReach.map((o) => (
              <li key={`${o.file}:${String(o.line)}`}>
                <code className="path">
                  {o.file}:{o.line}
                </code>
                <span>{o.why}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {result.skipped.length > 0 && (
        <Message tone="warning">
          Skipped {result.skipped.length}{' '}
          {result.skipped.length === 1 ? 'folder or file' : 'folders or files'} it couldn&apos;t
          read, e.g. <code className="path">{result.skipped[0]}</code>.
        </Message>
      )}
      {result.problems.length > 0 && (
        <section className="agent-group" aria-label="Problems">
          <div className="agent-group-head">
            <h2>Problems</h2>
          </div>
          {result.problems.map((p, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the list never changes order, and problems can repeat.
            <Message key={i} tone="warning">
              <pre className="plain">{p}</pre>
            </Message>
          ))}
        </section>
      )}
    </>
  );
}
