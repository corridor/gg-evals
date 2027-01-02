import { useEffect, useRef, useState } from 'react';
import {
  type AgentOn,
  type CatalogEntry,
  type FindResult,
  MAX_TASKS,
  type MissingKey,
  type Outcome,
  type RunHow,
  type RunOn,
  type RunResult,
  type Status,
  type SuggestResult,
  type TaskCount,
} from '../shared/api';
import { goingOn } from '../shared/other-model';
import { AgentSetup } from './AgentSetup';
import type { RunChoice } from './App';
import { canChangeModel, chosenFor } from './agent-model';
import { ConnectModel } from './ConnectModel';
import { cliNames, setUp } from './cli-setup';
import { Differs } from './Differs';
import { EVAL_SEARCH, EvalSearch } from './EvalSearch';
import { roughTokens, taskOptions, taskSteps, tokenSource, tokensPerTask } from './evals';
import { Flags } from './Flags';
import type { FindReason } from './finding';
import { shortDate } from './format';
import { cliNeeds, clisBlock, connectNeeded, hasGrader } from './grader';
import { HowItWorks } from './HowItWorks';
import { ArrowIcon, CloseIcon } from './icons';
import { ModelsSection, modelRows } from './ModelsSection';
import { ownModelOnKey, surelyFails } from './missing-key';
import { agentOnOr, connectedAny, graderOr, readerOf } from './models';
import { Picker, type PickerItem } from './Picker';
import { publishedCaption } from './PublishedScores';
import { bestFirst } from './published';
import { Question } from './Question';
import { aboutTime, earlierTime } from './time-left';
import { Failure, formatCount } from './ui';
import { useStart } from './use-start';

export interface Draft {
  tasks: TaskCount;
  /** What the person typed for each eval's customer; until then, the model the published results used. */
  customers: Record<string, string>;
  /** What the person chose to grade each eval; empty, or until then, for the engine's own choice. */
  graders: Record<string, string>;
  /** What each Claude Code agent runs on; until the person chooses, its sign-in. */
  agentsOn: Record<string, AgentOn>;
  /**
   * The model the person chose for each Claude Code agent that names none, and the one that any other agent is put on in
   * place of its own. Empty for neither.
   */
  agentModels: Record<string, string>;
  /** What the person chose for each eval that could look adversarial. */
  runsOn: Record<string, RunOn>;
  /** The agents whose own code the person looked at, by folder and id, each for API keys or for this computer: see checkedKey. */
  agentsChecked: Record<string, boolean>;
}

/**
 * What an agent was looked at for: that it only uses this computer says more than that it's on no subscription. By its
 * id, as another agent can get its name, and by its folder, as an agent in another can have the same id.
 */
export const checkedKey = (
  repo: string,
  agent: { name: string; id: string | null },
  on: RunOn,
): string => JSON.stringify([repo, on, agent.id ?? agent.name]);

export interface ComposerProps {
  /** Whether the first answer about which repository was open last is still to come. */
  starting: boolean;
  repo: string | null;
  recent: string[];
  onOpenRepo: (repo: string) => void;
  onChooseRepo: () => void;
  found: Outcome<FindResult> | null;
  finding: FindReason | null;
  onFindAgain: () => void;
  onAdd: (names: string[]) => Promise<Outcome<null> | null>;
  onAgents: () => void;
  agents: {
    name: string;
    id: string | null;
    hint: string;
    type: string;
    model: string | null;
    missingKey?: MissingKey;
    runs?: string | null;
  }[];
  catalog: Outcome<CatalogEntry[]> | null;
  onReloadCatalog: () => void;
  choice: RunChoice;
  onChoice: (next: Partial<RunChoice>) => void;
  draft: Draft;
  onDraft: (next: Partial<Draft>) => void;
  results: RunResult[];
  suggestions: Outcome<SuggestResult> | null;
  asking: boolean;
  onSuggest: (agent: string, again: boolean, model: string | null) => void;
  status: Outcome<Status> | null;
  checking: boolean;
  onCheck: () => void;
  onPoll: () => Promise<void>;
  onConnected: () => Promise<void>;
  /** The person asked for the screen that connects a model, whatever the run needs. */
  guideAsked: boolean;
  onGuideAsked: (asked: boolean) => void;
  /** Whether the person came to choose the agent's model, which is further down. */
  toModel?: boolean;
  /** Hears that they are there. */
  onAtModel?: () => void;
  running: boolean;
  onShowRunning: () => void;
  onStart: (
    evalId: string,
    agent: string,
    tasks: TaskCount,
    userModel: string | null,
    grader: string | null,
    how: RunHow,
  ) => void;
  /** Hears the way to start the run while it can start, and null while it can't, for the menu bar. */
  onCanStart?: (start: (() => void) | null) => void;
}

/** The question with its blanks, and the card that fills them in and starts the run. */
export function Composer(props: ComposerProps) {
  const { agents, catalog, choice, onChoice, draft, onDraft, status, running } = props;
  const entries = catalog?.ok ? catalog.value : null;
  const entry = entries?.find((e) => e.id === choice.evalId && e.cantRun === null) ?? null;
  // Picking an eval takes its list away, so the focus goes on to what is left to choose.
  const foot = useRef<HTMLElement>(null);
  const picked = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the eval changes.
  useEffect(() => {
    if (picked.current) foot.current?.querySelector('button')?.focus();
    picked.current = false;
  }, [entry?.id]);

  // An eval has a customer when the catalog names the model that played it in the published results.
  const published = entry?.publishedUserModel ?? null;
  const customer = entry ? (draft.customers[entry.id] ?? published ?? '').trim() : '';
  const adversarial = entry !== null && entry.couldLookAdversarial !== null;
  const runOn = adversarial ? (draft.runsOn[entry.id] ?? null) : null;
  const known = status?.ok ? status.value : null;
  // The engine's own choice of grader unless one is named.
  const grader =
    entry && hasGrader(entry)
      ? graderOr((draft.graders[entry.id] ?? '').trim(), entry.publishedGrader, runOn)
      : '';
  // A count from another eval can be more than this one has.
  const tasks = entry && draft.tasks !== 'all' && draft.tasks >= entry.tasks ? 'all' : draft.tasks;
  const reader = readerOf(status);
  const agent = agents.find((a) => a.name === choice.agent) ?? null;
  const agentOn =
    agent?.type === 'claude-code' ? agentOnOr(chosenFor(draft.agentsOn, agent.name), runOn) : null;
  const agentModel =
    (agent &&
      canChangeModel(agent) &&
      (chosenFor(draft.agentModels, agent.name) ?? ownModelOnKey(agent, known, runOn))) ||
    null;
  const agentChecked =
    props.repo !== null &&
    agent !== null &&
    runOn !== null &&
    draft.agentsChecked[checkedKey(props.repo, agent, runOn)] === true;
  // Before an eval is chosen, either CLI can suggest one.
  const needs =
    entry === null
      ? { any: true, clis: [] }
      : cliNeeds(entry, grader || null, agent?.type ?? null, agentOn, customer);
  const clis = status?.ok ? status.value.clis : null;
  const missing = clis === null || !needs ? [] : needs.clis.filter((c) => !setUp(clis, [c]));
  const graderChosen = entry !== null && Boolean(draft.graders[entry.id]);
  const customerChosen = entry !== null && draft.customers[entry.id] !== undefined;
  const models = {
    agent,
    agentOn,
    agentModel,
    grader,
    customer,
    graderChosen,
    customerChosen,
    runOn,
    agentChecked,
    status: known,
  };
  const rows = entry && modelRows({ entry, ...models });
  // Before an eval is chosen, a model can suggest one.
  const lacking = !rows || Boolean(rows.grader?.problem ?? rows.customer?.problem);
  // An engine that doesn't answer is said there too.
  const needed = known ? connectNeeded(known, needs, lacking) : status !== null;
  // Once the screen has been up, it stays to show what is connected, until it is put away.
  const [guided, setGuided] = useState(false);
  if (needed && !guided) setGuided(true);
  // Asked for from below it, it may be out of sight.
  const top = useRef<HTMLFormElement>(null);
  const [asks, setAsks] = useState(0);
  useEffect(() => {
    const shown = asks > 0 ? top.current?.querySelector<HTMLElement>('.guide') : null;
    shown?.scrollIntoView({ block: 'nearest' });
    shown?.querySelector<HTMLElement>('button')?.focus();
  }, [asks]);
  const connect = () => {
    props.onGuideAsked(true);
    setAsks((n) => n + 1);
  };
  const { toModel = false } = props;
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, as the person comes.
  useEffect(() => {
    if (!toModel) return;
    top.current?.querySelector('.models')?.scrollIntoView({ block: 'center' });
    top.current
      ?.querySelector<HTMLElement>('button[aria-label="Change the agent\'s model"]')
      ?.focus({ preventScroll: true });
    props.onAtModel?.();
  }, [toModel]);
  const guide = needed || (known !== null && (guided || props.guideAsked));

  let waiting: string | null = null;
  if (choice.agent === null) waiting = 'Choose an agent first';
  else if (entry === null) waiting = 'Choose an eval';
  else if (adversarial && runOn === null) waiting = 'Choose what it runs on';
  else if (missing.length > 0) waiting = `Waiting for ${cliNames(missing)}`;
  else if (needed && known && !connectedAny(known)) waiting = 'Connect a model';
  else if (clis !== null && clisBlock(clis, needs)) waiting = 'Choose a grader';
  else if (rows?.agent?.problem) waiting = "The agent's model needs a look";
  else if (surelyFails(agent)) waiting = `Set ${agent?.missingKey?.variable ?? 'its key'} first`;
  else if (runOn !== null && agentOn === null && !agentChecked)
    waiting = 'Check what the agent uses';
  else if (rows?.grader?.problem) waiting = 'The grader needs a look';
  else if (rows?.customer?.problem) waiting = 'Choose who plays the customer';
  const canStart = waiting === null && !running;
  const likelyFails = entry !== null && Boolean(agent?.missingKey) && !agentModel;

  const start = () => {
    if (canStart && entry && choice.agent !== null)
      props.onStart(
        entry.id,
        choice.agent,
        tasks,
        published === null ? null : customer,
        grader === '' ? null : grader,
        { agentOn, agentModel, runOn, agentChecked },
      );
  };
  useStart(canStart, start, props.onCanStart);

  const needsAgent = props.repo === null || agents.length === 0;

  return (
    <>
      <Question
        agent={
          needsAgent ? (
            <span className="blank">
              <span className="picker-label">your agent</span>
            </span>
          ) : (
            <Picker
              name="Agent"
              label={choice.agent ?? 'your agent'}
              className={`blank${choice.agent ? ' filled' : ''}`}
              items={agents.map((a) => ({ value: a.name, label: a.name, hint: a.hint }))}
              selected={choice.agent}
              searchable={agents.length > 6}
              onPick={(name) => {
                onChoice({ agent: name });
              }}
              footer={(close) => (
                <button
                  type="button"
                  className="picker-action"
                  onClick={() => {
                    close();
                    props.onAgents();
                  }}
                >
                  Find, save or remove agents
                </button>
              )}
            />
          )
        }
        evalName={
          entry ? (
            <button
              type="button"
              className="blank filled"
              aria-label={`Eval: ${entry.title}. Choose another`}
              onClick={() => {
                onChoice({ evalId: null });
              }}
            >
              <span className="picker-label">{entry.title}</span>
              <CloseIcon />
            </button>
          ) : (
            <button
              type="button"
              className="blank"
              aria-label="Eval: none yet. Search for one"
              disabled={needsAgent}
              onClick={() => {
                document.getElementById(EVAL_SEARCH)?.focus();
              }}
            >
              <span className="picker-label">an eval</span>
            </button>
          )
        }
        names={{ agent: (!needsAgent && choice.agent) || '', evalName: entry?.title ?? '' }}
      />

      <form
        ref={top}
        className="sheet composer"
        onSubmit={(e) => {
          e.preventDefault();
          start();
        }}
      >
        {guide && status && (status.ok || catalog?.ok) && (
          <ConnectModel
            status={status}
            checking={props.checking}
            onCheck={props.onCheck}
            onPoll={props.onPoll}
            onChanged={props.onConnected}
            need={missing}
            onHide={() => {
              setGuided(false);
              props.onGuideAsked(false);
            }}
          />
        )}
        {needsAgent ? (
          <AgentSetup
            starting={props.starting}
            repo={props.repo}
            recent={props.recent}
            found={props.found}
            finding={props.finding}
            onOpen={props.onOpenRepo}
            onChoose={props.onChooseRepo}
            onFindAgain={props.onFindAgain}
            onAdd={props.onAdd}
            onAgents={props.onAgents}
          />
        ) : (
          <>
            {catalog && !catalog.ok ? (
              <div className="setup">
                <h2>Couldn&apos;t read the evals</h2>
                <Failure outcome={catalog} />
                <div className="setup-actions">
                  <button type="button" className="go" onClick={props.onReloadCatalog}>
                    Try again
                  </button>
                </div>
              </div>
            ) : entry ? (
              <Chosen
                entry={entry}
                agent={choice.agent}
                onModel={goingOn({ agentModel })}
                tasks={tasks}
                results={props.results}
              />
            ) : (
              <EvalSearch
                key={`${props.repo ?? ''} ${choice.agent ?? ''}`}
                entries={entries}
                agent={choice.agent}
                suggestions={props.suggestions}
                asking={props.asking}
                status={known}
                reader={reader}
                onSuggest={(again) => {
                  if (choice.agent !== null)
                    props.onSuggest(choice.agent, again, reader?.model ?? null);
                }}
                onPick={(evalId) => {
                  picked.current = true;
                  onChoice({ evalId });
                }}
              />
            )}
            {entry && (
              <ModelsSection
                repo={props.repo}
                entry={entry}
                {...models}
                onAgentModel={(model) => {
                  if (agent)
                    onDraft({ agentModels: { ...draft.agentModels, [agent.name]: model } });
                }}
                onAgentOn={(on) => {
                  if (agent) onDraft({ agentsOn: { ...draft.agentsOn, [agent.name]: on } });
                }}
                onRunOn={(on) => {
                  onDraft({ runsOn: { ...draft.runsOn, [entry.id]: on } });
                }}
                onAgentChecked={(yes) => {
                  if (props.repo !== null && agent && runOn !== null)
                    onDraft({
                      agentsChecked: {
                        ...draft.agentsChecked,
                        [checkedKey(props.repo, agent, runOn)]: yes,
                      },
                    });
                }}
                onGrader={(model) => {
                  onDraft({ graders: { ...draft.graders, [entry.id]: model } });
                }}
                onConnect={connect}
                onAddKey={() => {
                  // One that was set to run as its code asks would go on without the key.
                  if (agent && chosenFor(draft.agentModels, agent.name) === '') {
                    const { [agent.name]: _, ...others } = draft.agentModels;
                    onDraft({ agentModels: others });
                  }
                  connect();
                }}
                onAnother={() => {
                  onChoice({ evalId: null });
                }}
                onCustomer={(model) => {
                  onDraft({ customers: { ...draft.customers, [entry.id]: model } });
                }}
              />
            )}
            <footer className="sheet-foot" ref={foot}>
              <TasksPicker
                entry={entry}
                tasks={tasks}
                onPick={(next) => {
                  onDraft({ tasks: next });
                }}
              />
              <span className="sheet-wait" id="start-wait">
                {running ? (
                  <button type="button" className="text-button" onClick={props.onShowRunning}>
                    A run is still going
                  </button>
                ) : (
                  waiting
                )}
              </span>
              <button
                type="submit"
                className={likelyFails && canStart ? 'pill' : 'go'}
                disabled={!canStart}
                aria-describedby="start-wait"
              >
                {likelyFails && canStart ? (
                  'Run anyway'
                ) : (
                  <>
                    Start
                    <ArrowIcon />
                  </>
                )}
              </button>
            </footer>
          </>
        )}
      </form>
    </>
  );
}

/** The chosen eval in a few lines: what it tests, how big it is, what a run may use, and where others landed. */
function Chosen({
  entry,
  agent,
  tasks,
  results,
  onModel,
}: {
  entry: CatalogEntry;
  agent: string | null;
  onModel: string | null;
  tasks: TaskCount;
  results: RunResult[];
}) {
  const estimate = tokensPerTask(
    results,
    entry.id,
    agent,
    entry.publishedUserModel !== null,
    onModel,
  );
  const count = tasks === 'all' ? entry.tasks : tasks;
  const earlier = earlierTime(results, entry.id, agent, count, onModel);
  const published = bestFirst(entry.published);
  const some =
    tasks === 'all' ? 'All tasks' : count === 1 ? '1 task' : `${formatCount(count)} tasks`;
  return (
    <div className="chosen">
      <p className="chosen-about">{entry.description}</p>
      <dl className="chosen-facts">
        <div>
          <dt>Tasks</dt>
          <dd>{formatCount(entry.tasks)}</dd>
          <dd className="chosen-small">
            {entry.kind === 'question' ? 'questions' : 'jobs'} for your agent. <HowItWorks />
          </dd>
        </div>
        {earlier && (
          <div>
            <dt>Time for {some}</dt>
            <dd>{aboutTime(earlier.seconds)}</dd>
            <dd className="chosen-small">from your run on {shortDate(earlier.when)}</dd>
          </div>
        )}
        {estimate && (
          <div>
            <dt>Tokens for {some}</dt>
            <dd>about {roughTokens(estimate.perTask * count)}</dd>
            <dd className="chosen-small">{tokenSource(estimate)}</dd>
          </div>
        )}
        {entry.needs.length > 0 && (
          <div>
            <dt>Needs</dt>
            <dd>{entry.needs.join(', ')}</dd>
          </div>
        )}
        <div>
          <dt>License</dt>
          <dd>{entry.licenses.join(', ') || 'not recorded'}</dd>
        </div>
      </dl>
      {published.length > 0 && (
        <div className="chosen-published">
          <p>{publishedCaption(entry.publishedTasks)}</p>
          <Flags published={published} />
        </div>
      )}
      {entry.note && <p className="chosen-note">{entry.note}</p>}
      <Differs entry={entry} />
    </div>
  );
}

const HINTS: Record<number, string> = { 5: 'a first look', 20: 'rough', 100: 'closer' };

/** How wide a range each size of run leaves, drawn. */
const Width = ({ points }: { points: number }) => (
  <span className="width-glyph" aria-hidden="true">
    <span style={{ width: `${String(Math.min(100, points * 2))}%` }} />
  </span>
);

function TasksPicker({
  entry,
  tasks,
  onPick,
}: {
  entry: CatalogEntry | null;
  tasks: TaskCount;
  onPick: (tasks: TaskCount) => void;
}) {
  const items: PickerItem[] = taskOptions(entry?.tasks ?? null).map(({ tasks: n, points }) =>
    n === 'all'
      ? {
          value: 'all',
          label: entry ? `All ${formatCount(entry.tasks)} tasks` : 'All tasks',
          hint: 'the whole eval, can take hours',
          aside: <Width points={points} />,
        }
      : {
          value: String(n),
          label: `${String(n)} tasks`,
          hint: `${HINTS[n] ?? ''}, give or take ${String(points)} points`,
          aside: <Width points={points} />,
        },
  );
  const label =
    tasks === 'all'
      ? entry
        ? `All ${formatCount(entry.tasks)} tasks`
        : 'All tasks'
      : `${formatCount(tasks)} ${tasks === 1 ? 'task' : 'tasks'}`;
  return (
    <Picker
      name="Tasks"
      label={label}
      items={items}
      selected={String(tasks)}
      onPick={(value) => {
        onPick(value === 'all' ? 'all' : Number(value));
      }}
      footer={(close) => (
        <CustomTasks
          now={tasks}
          max={entry?.tasks ?? MAX_TASKS}
          onPick={(n) => {
            onPick(n);
            close();
          }}
        />
      )}
    />
  );
}

function CustomTasks({
  now,
  max,
  onPick,
}: {
  now: TaskCount;
  max: number;
  onPick: (n: number) => void;
}) {
  const [text, setText] = useState(
    now === 'all' || taskSteps(null).includes(now) ? '' : String(now),
  );
  const n = Number(text);
  const ok = Number.isInteger(n) && n >= 1 && n <= max;
  const use = () => {
    if (ok) onPick(n);
  };
  return (
    <div className="custom-tasks">
      <label htmlFor="custom-tasks">Custom</label>
      <input
        id="custom-tasks"
        type="text"
        inputMode="numeric"
        placeholder={`1 to ${formatCount(max)}`}
        autoComplete="off"
        value={text}
        aria-invalid={text !== '' && !ok}
        onChange={(e) => {
          setText(e.target.value.trim());
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.metaKey || e.ctrlKey) return;
          e.preventDefault();
          use();
        }}
      />
      <button type="button" className="pill" disabled={!ok} onClick={use}>
        Use
      </button>
      {text !== '' && !ok && (
        <p className="field-problem" role="alert">
          Enter a whole number from 1 to {formatCount(max)}.
        </p>
      )}
    </div>
  );
}
