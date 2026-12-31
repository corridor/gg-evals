import { type ReactNode, useContext, useRef } from 'react';
import { whatIs } from '../agent-groups';
import { canChangeModel } from '../agent-model';
import { folderName } from '../format';
import { frameworkName } from '../history';
import { ArrowIcon, CheckIcon, ChevronIcon, CloseIcon, FolderIcon } from '../icons';
import { NeedLine } from '../NeedLine';
import { AddHelpContext } from '../proposal';
import { Question } from '../Question';
import { Failure, Whole } from '../ui';
import type { Moment } from './moments';
import {
  AgentOptions,
  Connect,
  Guide,
  momentText,
  NotThisOne,
  Reading,
  RunAbout,
  tasksText,
  Unlisted,
  Unsure,
  useFocusNext,
} from './parts';
import { type First, type FirstProps, useFirst } from './use-first';

/** The Run screen until the first run in a folder: the question, filled in as its three steps are done. */
export function FirstScreen(props: FirstProps) {
  const first = useFirst(props);
  const screen = useRef<HTMLDivElement>(null);
  useFocusNext(screen, first.moment);
  const start = first.moment === 'folder' || first.moment === 'starting';
  return (
    <div ref={screen} className="first">
      <Sentence first={first} />
      <Guide first={first} />
      {start ? <Start first={first} /> : <Steps first={first} />}
      <p className="visually-hidden" role="status">
        {momentText(first)}
      </p>
    </div>
  );
}

function Sentence({ first }: { first: First }) {
  const { moment, saved, chosen, run, saving, props } = first;
  const known = moment === 'found' || stepOf(moment) === 3 ? first.name : null;
  const ready = moment === 'ready' ? run : null;
  const evalName = (ready?.entry ?? chosen)?.title ?? '';
  return (
    <Question
      agent={
        moment === 'folder' ? (
          <button
            type="button"
            className="blank"
            aria-label="Your agent: none yet. Choose its folder"
            onClick={props.onChooseRepo}
          >
            <span className="picker-label">your agent</span>
            <ChevronIcon />
          </button>
        ) : known && saved ? (
          <button
            type="button"
            className="blank filled"
            title={known}
            aria-label={`Agent: ${known}. Choose another`}
            disabled={saving}
            onClick={first.chooseAgain}
          >
            <span className="picker-label">{known}</span>
            <ChevronIcon />
          </button>
        ) : (
          <span className={`blank${known ? ' first-maybe' : ''}`} title={known ?? undefined}>
            <span className="picker-label">{known ?? 'your agent'}</span>
          </span>
        )
      }
      evalName={
        ready && known ? (
          <button
            type="button"
            className="blank filled"
            aria-label={`Eval: ${evalName}. Choose another`}
            onClick={() => {
              props.onEveryChoice(known, null);
            }}
          >
            <span className="picker-label">{evalName}</span>
            <ChevronIcon />
          </button>
        ) : chosen ? (
          <button
            type="button"
            className="blank filled"
            aria-label={`Eval: ${evalName}. Leave it out`}
            onClick={() => {
              props.onChoice({ evalId: null });
            }}
          >
            <span className="picker-label">{evalName}</span>
            <CloseIcon />
          </button>
        ) : (
          <span className="first-later">an eval</span>
        )
      }
      names={{ agent: known ?? '', evalName }}
    />
  );
}

function Start({ first: { moment, props } }: { first: First }) {
  if (moment === 'starting')
    return (
      <div className="sheet setup">
        <div className="indeterminate" aria-hidden="true" />
      </div>
    );
  return (
    <div className="sheet setup" data-now="">
      <h2>Start with the folder your agent is in</h2>
      <p>
        gg-eval looks for your agent there and only reads files. Then your agent answers a few
        questions, and you see its score.
      </p>
      <div className="setup-actions">
        <button type="button" className="go" onClick={props.onChooseRepo}>
          Choose folder…
        </button>
        {props.recent.slice(0, 3).map((folder) => (
          <button
            key={folder}
            type="button"
            className="pill"
            title={folder}
            onClick={() => {
              props.onOpenRepo(folder);
            }}
          >
            <FolderIcon />
            {folderName(folder)}
          </button>
        ))}
      </div>
    </div>
  );
}

const stepOf = (moment: Moment): 2 | 3 =>
  moment === 'ready' || moment === 'saved' || moment === 'unlisted' ? 3 : 2;

function Steps({ first }: { first: First }) {
  const { moment, agent, name, saved, entry, saving, problem, props } = first;
  const { tasks } = props.draft;
  const { looked } = useContext(AddHelpContext);
  const repo = folderName(props.repo ?? '');
  const now = stepOf(moment);
  const proposed = looked.at === 'done' && looked.outcome.ok ? looked.outcome.value.agents : [];
  const one =
    (now === 3 && !first.typed) ||
    (moment === 'found' && first.options.length === 1) ||
    looked.at === 'saving' ||
    proposed.length === 1;
  const change = (what: string, onClick: () => void) => (
    <button
      type="button"
      className="pill"
      disabled={saving || looked.at === 'saving'}
      aria-label={`Change ${what}`}
      onClick={onClick}
    >
      Change
    </button>
  );
  return (
    <ol className="sheet first-steps">
      <Step
        n={1}
        now={now}
        title="Where is your agent?"
        got={<strong>{repo}</strong>}
        change={change('the folder', props.onChooseRepo)}
      />
      <Step
        n={2}
        now={now}
        title={one ? 'Is this it?' : 'Which is your agent?'}
        got={
          <>
            <strong>{name}</strong>
            {agent && (
              <span className="muted">
                {/* What it starts or asks is said whole in the next step. */}
                <Whole>{agent.runs ? frameworkName(agent.type) : whatIs(agent, saved)}</Whole>
              </span>
            )}
          </>
        }
        change={change('the agent', first.chooseAgain)}
      >
        {moment === 'found' && agent ? (
          <>
            <AgentOptions first={first} />
            {problem && !problem.ok && <Failure outcome={problem} />}
            {first.notKept && (
              <p className="model-problem" role="status">
                {name} isn&apos;t in gg-eval.yaml any more. Save it again to go on.
              </p>
            )}
            <div className="setup-actions">
              <button
                type="button"
                className="go"
                disabled={saved ? saving : !first.canSave}
                onClick={first.goOn}
              >
                {saving
                  ? 'Saving…'
                  : saved
                    ? `Continue with ${agent.name}`
                    : `Yes, save ${agent.name}`}
              </button>
            </div>
            {!saved && (
              <p className="add-note">
                Saving adds it to gg-eval.yaml in {repo}. It doesn&apos;t run anything.
              </p>
            )}
            <NotThisOne key={agent.name} first={first} />
          </>
        ) : moment === 'unsure' || moment === 'helped' ? (
          <Unsure first={first} />
        ) : (
          <Reading first={first} />
        )}
      </Step>
      <Step n={3} now={now} title={`Run ${tasksText(tasks, entry)}`}>
        {moment === 'ready' ? <Run first={first} /> : <Unlisted first={first} />}
      </Step>
    </ol>
  );
}

function Run({ first }: { first: First }) {
  const { agent, run, props } = first;
  const { catalog } = props;
  if (!agent) return null;
  const another = (
    <button
      type="button"
      className="pill"
      onClick={() => {
        props.onEveryChoice(agent.name, null);
      }}
    >
      {run ? 'Another eval' : 'Choose an eval'}
    </button>
  );
  if (catalog === null) return <div className="indeterminate" aria-hidden="true" />;
  if (!catalog.ok)
    return (
      <>
        <h3>Couldn&apos;t read the evals</h3>
        <Failure outcome={catalog} />
        <div className="setup-actions">
          <button type="button" className="go" onClick={props.onReloadCatalog}>
            Try again
          </button>
        </div>
      </>
    );
  if (!run) return <div className="setup-actions">{another}</div>;
  return (
    <>
      <h3>{run.entry.title}</h3>
      <RunAbout run={run} agent={agent} />
      {run.connect && props.status?.ok && (
        <p className="first-need">
          <NeedLine entry={run.entry} status={props.status.value} />
        </p>
      )}
      <Connect first={first} />
      <div className="setup-actions">
        {run.blocked && !run.connect && props.status ? (
          <button
            type="button"
            className="go"
            onClick={() => {
              props.onEveryChoice(agent.name, run.entry.id);
            }}
          >
            {run.rows.agent?.problem ? 'Choose its model' : 'Choose a grader'}
          </button>
        ) : (
          <button type="button" className="go" disabled={!first.canStart} onClick={first.start}>
            Start
            <ArrowIcon />
          </button>
        )}
        {agent.missingKey && canChangeModel(agent) && !run.blocked && (
          <button
            type="button"
            className="pill"
            onClick={() => {
              props.onEveryChoice(agent.name, run.entry.id);
            }}
          >
            Choose another model
          </button>
        )}
        {another}
        {props.running && (
          <button type="button" className="text-button" onClick={props.onShowRunning}>
            A run is still going
          </button>
        )}
      </div>
    </>
  );
}

function Step({
  n,
  now,
  title,
  got,
  change,
  children,
}: {
  n: number;
  now: number;
  title: string;
  /** What it gave, once it is done. */
  got?: ReactNode;
  change?: ReactNode;
  children?: ReactNode;
}) {
  const state = n < now ? 'done' : n === now ? 'now' : 'later';
  return (
    <li
      className="first-step"
      aria-current={state === 'now' ? 'step' : undefined}
      data-now={state === 'now' ? '' : undefined}
    >
      <span className={`step-mark first-mark ${state}`}>
        {state === 'done' ? <CheckIcon /> : n}
      </span>
      <div className="first-step-body">
        <h2 className={`first-step-title ${state}`}>
          {title}
          {state === 'done' && <span className="visually-hidden">, done</span>}
        </h2>
        {state === 'now' && children}
        {state === 'done' && <div className="first-got">{got}</div>}
      </div>
      {state === 'done' && change}
    </li>
  );
}
