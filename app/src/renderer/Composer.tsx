import { useEffect, useRef, useState } from 'react';
import {
  type CatalogEntry,
  customerModelProblem,
  type FindResult,
  graderModelProblem,
  MAX_MODEL_NAME,
  MAX_TASKS,
  type Outcome,
  type RunResult,
  type Status,
  type SuggestResult,
  type TaskCount,
} from '../shared/api';
import type { GgLoginService } from '../shared/gg-login';
import { AgentSetup } from './AgentSetup';
import type { RunChoice } from './App';
import { EVAL_SEARCH, EvalSearch } from './EvalSearch';
import { roughTokens, taskOptions, taskSteps, tokenSource, tokensPerTask } from './evals';
import { Flags } from './Flags';
import { graderLabel, graderNote, guideShown, hasGrader, loginBlocks, loginNeeds } from './grader';
import { ArrowIcon, ChevronIcon, CloseIcon } from './icons';
import { LoginGuide } from './LoginGuide';
import { loginReady, readyFrom } from './login-steps';
import { Picker, type PickerItem } from './Picker';
import { Popover } from './Popover';
import { PUBLISHED_CAPTION } from './PublishedScores';
import { bestFirst } from './published';
import { Question } from './Question';
import { startsRun } from './shortcut';
import { Failure, formatCount } from './ui';

export interface Draft {
  tasks: TaskCount;
  /** What the person typed for each eval's customer; until then, the model the published results used. */
  customers: Record<string, string>;
  /** What the person chose to grade each eval; empty, or until then, for the engine's own choice. */
  graders: Record<string, string>;
}

export interface ComposerProps {
  /** Whether the first answer about which repository was open last is still to come. */
  starting: boolean;
  repo: string | null;
  recent: string[];
  onOpenRepo: (repo: string) => void;
  onChooseRepo: () => void;
  found: Outcome<FindResult> | null;
  finding: boolean;
  onFindAgain: () => void;
  onAdd: (names: string[]) => Promise<Outcome<null> | null>;
  onAgents: () => void;
  agents: { name: string; hint: string; type: string }[];
  catalog: Outcome<CatalogEntry[]> | null;
  onReloadCatalog: () => void;
  choice: RunChoice;
  onChoice: (next: Partial<RunChoice>) => void;
  draft: Draft;
  onDraft: (next: Partial<Draft>) => void;
  results: RunResult[];
  suggestions: Outcome<SuggestResult> | null;
  asking: boolean;
  onSuggest: (agent: string, again: boolean) => void;
  status: Outcome<Status> | null;
  checking: boolean;
  onCheck: () => void;
  onPoll: () => Promise<void>;
  loginStopped: boolean;
  service: GgLoginService;
  onRetryGgLogin: () => void;
  /** The person asked to see how to set gg-login up, whatever the run needs. */
  guideAsked: boolean;
  running: boolean;
  onShowRunning: () => void;
  onStart: (
    evalId: string,
    agent: string,
    tasks: TaskCount,
    userModel: string | null,
    grader: string | null,
  ) => void;
  /** Hears the way to start the run while it can start, and null while it can't, for the menu bar. */
  onCanStart?: (start: (() => void) | null) => void;
}

/** What the menu bar hears: the way to start while the card's Start is enabled, else null. */
export const menuStart = (canStart: boolean, start: () => void): (() => void) | null =>
  canStart ? start : null;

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
  const customerProblem = published === null ? null : customerModelProblem(customer);
  // The engine's own choice of grader unless one is named.
  const grader = entry && hasGrader(entry) ? (draft.graders[entry.id] ?? '').trim() : '';
  const graderProblem = grader === '' ? null : graderModelProblem(grader);
  // A count from another eval can be more than this one has.
  const tasks = entry && draft.tasks !== 'all' && draft.tasks >= entry.tasks ? 'all' : draft.tasks;
  const ready = readyFrom(status);
  const down = ready === false;
  // Before an eval is chosen, gg-login is what suggests one.
  const agentType = agents.find((a) => a.name === choice.agent)?.type ?? null;
  // Before an eval is chosen, gg-login is what suggests one, with either CLI.
  const needs =
    entry === null ? { any: true, clis: [] } : loginNeeds(entry, grader || null, agentType);
  const login = status?.ok ? status.value.ggLogin : null;
  // Ready as this run needs it: the CLIs it needs in particular, as well as either.
  const loginFits =
    login !== null && loginReady(login) && (needs?.clis ?? []).every((c) => login.clis.includes(c));
  // Once the guide has been up, it stays to show gg-login turning ready, until it is put away.
  const [guided, setGuided] = useState(false);
  const wanted = needs !== null || props.guideAsked;
  if (status !== null && !loginFits && wanted && !guided) setGuided(true);
  const guide =
    status !== null &&
    guideShown({ ready: loginFits, needed: needs !== null, asked: props.guideAsked, guided });

  let waiting: string | null = null;
  if (choice.agent === null) waiting = 'Choose an agent first';
  else if (entry === null) waiting = 'Choose an eval';
  else if (customerProblem) waiting = 'The customer model needs a look';
  else if (graderProblem) waiting = 'The grader needs a look';
  else if (login !== null && loginBlocks(login, needs)) waiting = 'Waiting for gg-login';
  const canStart = waiting === null && !running;

  const start = () => {
    if (canStart && entry && choice.agent !== null)
      props.onStart(
        entry.id,
        choice.agent,
        tasks,
        published === null ? null : customer,
        grader === '' ? null : grader,
      );
  };
  const latest = useRef(start);
  latest.current = start;
  const { onCanStart } = props;
  // The menu bar's Start is the card's: there exactly when the card's button is enabled.
  useEffect(() => {
    onCanStart?.(menuStart(canStart, () => latest.current()));
  }, [canStart, onCanStart]);
  useEffect(
    () => () => {
      onCanStart?.(null);
    },
    [onCanStart],
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (startsRun(e)) {
        e.preventDefault();
        latest.current();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, []);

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
                  Find or save agents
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
      />

      <form
        className="sheet composer"
        onSubmit={(e) => {
          e.preventDefault();
          start();
        }}
      >
        {guide && status && (status.ok || catalog?.ok) && (
          <LoginGuide
            status={status}
            service={props.service}
            onRetry={props.onRetryGgLogin}
            checking={props.checking}
            onCheck={props.onCheck}
            onPoll={props.onPoll}
            stopped={props.loginStopped}
            need={needs?.clis ?? []}
            onHide={() => {
              setGuided(false);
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
              <Chosen entry={entry} agent={choice.agent} tasks={tasks} results={props.results} />
            ) : (
              <EvalSearch
                key={`${props.repo ?? ''} ${choice.agent ?? ''}`}
                entries={entries}
                agent={choice.agent}
                suggestions={props.suggestions}
                asking={props.asking}
                canSuggest={!down}
                onSuggest={(again) => {
                  if (choice.agent !== null) props.onSuggest(choice.agent, again);
                }}
                onPick={(evalId) => {
                  picked.current = true;
                  onChoice({ evalId });
                }}
              />
            )}
            {entry && hasGrader(entry) && (
              <GraderNote
                grader={grader === '' ? null : grader}
                published={entry.publishedGrader}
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
              {entry && hasGrader(entry) && (
                <GraderPill
                  model={draft.graders[entry.id] ?? ''}
                  published={entry.publishedGrader}
                  status={status?.ok ? status.value : null}
                  problem={graderProblem}
                  onChange={(model) => {
                    onDraft({ graders: { ...draft.graders, [entry.id]: model } });
                  }}
                />
              )}
              {entry && published !== null && (
                <CustomerPill
                  model={draft.customers[entry.id] ?? published}
                  published={published}
                  problem={customerProblem}
                  onChange={(model) => {
                    onDraft({ customers: { ...draft.customers, [entry.id]: model } });
                  }}
                />
              )}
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
                className="go"
                disabled={!canStart}
                aria-describedby="start-wait"
              >
                Start
                <ArrowIcon />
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
}: {
  entry: CatalogEntry;
  agent: string | null;
  tasks: TaskCount;
  results: RunResult[];
}) {
  const estimate = tokensPerTask(results, entry.id, agent, entry.publishedUserModel !== null);
  const count = tasks === 'all' ? entry.tasks : tasks;
  const published = bestFirst(entry.published);
  return (
    <div className="chosen">
      <p className="chosen-about">{entry.description}</p>
      <dl className="chosen-facts">
        <div>
          <dt>Tasks</dt>
          <dd>{formatCount(entry.tasks)}</dd>
        </div>
        <div>
          <dt>{tasks === 'all' ? 'All of them use' : `${formatCount(count)} of them use`}</dt>
          <dd>
            {estimate ? `about ${roughTokens(estimate.perTask * count)} tokens` : 'tokens unknown'}
          </dd>
          <dd className="chosen-small">
            {estimate ? tokenSource(estimate) : 'a first run will say'}
          </dd>
        </div>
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
          <p>{PUBLISHED_CAPTION}</p>
          <Flags published={published} />
        </div>
      )}
      {entry.note && <p className="chosen-note">{entry.note}</p>}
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

function GraderNote({ grader, published }: { grader: string | null; published: string | null }) {
  const note = graderNote(grader, published);
  return note && <p className="grader-note">{note}</p>;
}

/** The model that grades the answers, for an eval without a customer: the engine's own choice, or one named. */
function GraderPill({
  model,
  published,
  status,
  problem,
  onChange,
}: {
  model: string;
  published: string | null;
  status: Status | null;
  problem: string | null;
  onChange: (model: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (open) field.current?.select();
  }, [open]);
  const name = model.trim();
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      className="model-pick"
      trigger={({ ref, ...rest }) => (
        <button
          {...rest}
          ref={ref}
          type="button"
          className={`pill${problem ? ' pill-problem' : ''}`}
          aria-haspopup="dialog"
        >
          <span className="picker-label">{graderLabel(model, published, status)}</span>
          <ChevronIcon />
        </button>
      )}
    >
      <label htmlFor="run-grader">Grader model</label>
      <p
        id="run-grader-about"
        className={`model-about${problem ? ' field-problem' : ''}`}
        role="status"
      >
        {problem ??
          'A model grades each answer. Leave this empty for your Claude Code or Codex, through gg-login, or name one you have an API key for.'}
      </p>
      <input
        ref={field}
        id="run-grader"
        type="text"
        value={model}
        placeholder="Your Claude Code or Codex"
        maxLength={MAX_MODEL_NAME}
        spellCheck={false}
        autoComplete="off"
        aria-describedby="run-grader-about"
        aria-invalid={problem !== null}
        onChange={(e) => {
          onChange(e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.metaKey || e.ctrlKey) return;
          e.preventDefault();
          if (problem === null) setOpen(false);
        }}
      />
      <div className="model-choices">
        <button
          type="button"
          className="published-model"
          aria-pressed={name === ''}
          onClick={() => {
            onChange('');
          }}
        >
          <span className="model-choice-name">Your Claude Code or Codex</span>
          <span>through gg-login, on your subscription</span>
        </button>
        {published !== null && (
          <button
            type="button"
            className="published-model"
            aria-pressed={name === published}
            onClick={() => {
              onChange(published);
            }}
          >
            <code>{published}</code>
            <span>the published results&apos; grader, on your API key for it</span>
          </button>
        )}
      </div>
    </Popover>
  );
}

/** The model that plays the customer, for an eval that has one. */
function CustomerPill({
  model,
  published,
  problem,
  onChange,
}: {
  model: string;
  published: string;
  problem: string | null;
  onChange: (model: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (open) field.current?.select();
  }, [open]);
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      className="model-pick"
      trigger={({ ref, ...rest }) => (
        <button
          {...rest}
          ref={ref}
          type="button"
          className={`pill${problem ? ' pill-problem' : ''}`}
          aria-haspopup="dialog"
        >
          <span className="picker-label">
            Customer: {model.trim().split('/').pop() || 'no model'}
          </span>
          <ChevronIcon />
        </button>
      )}
    >
      <label htmlFor="run-customer">Customer model</label>
      <p
        id="run-customer-about"
        className={`model-about${problem ? ' field-problem' : ''}`}
        role="status"
      >
        {problem ?? 'A model plays the customer your agent talks to, on your API key for it.'}
      </p>
      <input
        ref={field}
        id="run-customer"
        type="text"
        value={model}
        maxLength={MAX_MODEL_NAME}
        spellCheck={false}
        autoComplete="off"
        aria-describedby="run-customer-about"
        aria-invalid={problem !== null}
        onChange={(e) => {
          onChange(e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.metaKey || e.ctrlKey) return;
          e.preventDefault();
          if (problem === null) setOpen(false);
        }}
      />
      <button
        type="button"
        className="published-model"
        aria-pressed={model.trim() === published}
        onClick={() => {
          onChange(published);
        }}
      >
        <code>{published}</code>
        <span>
          {model.trim() === published ? 'in the published results' : 'use the published one'}
        </span>
      </button>
    </Popover>
  );
}
