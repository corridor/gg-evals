import { type ReactNode, type RefObject, useContext, useEffect, useState } from 'react';
import type { FoundAgent, Proposal } from '../../shared/api';
import { AddHelp, MissingAgent } from '../AddHelp';
import { AgentGroups, AgentWhere } from '../AgentGroups';
import { AgentSetup } from '../AgentSetup';
import { agentGroups } from '../agent-groups';
import { ConnectModel } from '../ConnectModel';
import { folderName, rangeText } from '../format';
import { CheckIcon, ChevronIcon, FolderIcon, FrameworkIcon } from '../icons';
import type { ModelRow } from '../models';
import { NothingSure } from '../NothingSure';
import { AddHelpContext } from '../proposal';
import { comparable } from '../published';
import { AskCost, AskedView, AskForm, MissingKeyNote, USUAL_QUESTION } from '../TryAgent';
import { Failure, formatCount } from '../ui';
import { type Asked, answered, type FirstRun } from './moments';
import type { First } from './use-first';

/** Opens the folder dialog, or one of the folders opened before. */
export function FolderButtons({ first: { props } }: { first: First }) {
  return (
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
  );
}

/** Reading the folder, that it couldn't be read, or that it has no agent: the same as on the screen there is now. */
export const Reading = ({ first: { props } }: { first: First }) => (
  <AgentSetup
    {...props}
    onOpen={props.onOpenRepo}
    onChoose={props.onChooseRepo}
    onFindAgain={props.onFindAgain}
  />
);

/** What to do when nothing sure was found, or what Claude Code makes of it. `proposed` saves what it found and goes on. */
export function Unsure({
  first,
  proposed,
}: {
  first: First;
  proposed: (proposal: Proposal, saving: boolean) => ReactNode;
}) {
  const { repo, found, onChooseRepo } = first.props;
  const { looked } = useContext(AddHelpContext);
  if (repo === null || !found?.ok) return null;
  const { help } = found.value;
  // With what Claude Code says, or while it looks, the others are out of the way.
  const idle = looked.at === 'idle' || (looked.at === 'done' && !looked.outcome.ok);
  const any = found.value.found.length + found.value.listed.length > 0;
  return (
    <div className="setup">
      {idle && any ? (
        <NothingSure repo={repo} help={help} />
      ) : (
        <AddHelp repo={repo} help={help} others={any} onChoose={onChooseRepo} proposed={proposed} />
      )}
      {idle && first.others.length > 0 && (
        <>
          <h2>Is it one of these?</h2>
          <Others first={first} />
        </>
      )}
    </div>
  );
}

/** The agents that may not be the person's own, each with why, to go on with one all the same. */
function Others({ first }: { first: First }) {
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  return (
    <AgentGroups
      groups={agentGroups(first.others, folderName(first.props.repo ?? ''))}
      toggled={toggled}
      onToggle={(key, open) => {
        setToggled((t) => ({ ...t, [key]: open }));
      }}
    >
      {(agents) => (
        <ul className="setup-agents">
          {agents.map((a) => (
            <li key={a.name}>
              <button
                type="button"
                className="setup-agent"
                onClick={() => {
                  first.pick(a.name);
                }}
              >
                <span className="eval-row-text">
                  <span className="eval-row-title">{a.name}</span>
                  <AgentWhere agent={a} saved={false} />
                </span>
                <span className="setup-save">Choose</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </AgentGroups>
  );
}

/** The agent it is about, or the ones it could be, with the likeliest chosen. */
export function AgentOptions({ first }: { first: First }) {
  const { agent, options } = first;
  if (!agent) return null;
  if (options.length === 1) return <AgentLine agent={agent} saved={first.saved} />;
  return (
    <fieldset className="first-options" disabled={first.doing !== null}>
      <legend className="visually-hidden">Which agent</legend>
      {options.map((a) => (
        <label key={a.name}>
          <input
            type="radio"
            name="first-agent"
            className="visually-hidden"
            checked={a.name === agent.name}
            onChange={() => {
              first.pick(a.name);
            }}
          />
          <AgentLine
            agent={a}
            saved={first.props.found?.ok === true && first.props.found.value.listed.includes(a)}
          />
          <span className="first-tick" aria-hidden="true">
            {a.name === agent.name && <CheckIcon />}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

export const AgentLine = ({ agent, saved }: { agent: FoundAgent; saved: boolean }) => (
  <span className="first-agent">
    <span className="framework-tile">
      <FrameworkIcon type={agent.type} />
    </span>
    <span className="eval-row-text">
      <span className="eval-row-title">{agent.name}</span>
      <AgentWhere agent={agent} saved={saved} />
    </span>
  </span>
);

/** For when the person's agent isn't the one shown: the others found, Claude Code, or by hand. Folded away. */
export function NotThisOne({ first }: { first: First }) {
  const { repo, found } = first.props;
  if (repo === null || !found?.ok) return null;
  return (
    <div className="first-else">
      {first.others.length > 0 && (
        <details className="disclosure">
          <summary className="pill">
            {String(first.others.length)} more that may not be yours
            <ChevronIcon />
          </summary>
          <Others first={first} />
        </details>
      )}
      <MissingAgent repo={repo} help={found.value.help} />
    </div>
  );
}

/** What was asked and what came back. */
export const Answer = ({ asked }: { asked: Asked }) => (
  <div className="first-answer">
    <p className="first-asked">{asked.question.trim() || USUAL_QUESTION}</p>
    <AskedView outcome={asked.outcome} />
  </div>
);

/** What asking the agent a question will do, before it is asked. */
export const AskNote = ({ agent, children }: { agent: FoundAgent; children?: ReactNode }) => (
  <>
    <MissingKeyNote agent={agent} />
    <p className="add-note">
      {children}Asks it &ldquo;{USUAL_QUESTION}&rdquo; <AskCost agent={agent} />
    </p>
  </>
);

/** A question of the person's own, or the usual one. */
export const AskQuestion = ({ first, agent }: { first: First; agent: FoundAgent }) => (
  <div className="try-agent">
    <AskForm
      agent={agent}
      main
      asking={first.doing === 'ask'}
      onAsk={(question) => {
        first.go('ask', question);
      }}
      onCancel={first.cancel}
    />
  </div>
);

export function DontSave({ disabled }: { disabled: boolean }) {
  const { onDismiss } = useContext(AddHelpContext);
  return (
    <button type="button" className="pill" disabled={disabled} onClick={onDismiss}>
      Don&apos;t save
    </button>
  );
}

export const SaveProblem = ({ first: { problem } }: { first: First }) =>
  problem && !problem.ok ? <Failure outcome={problem} /> : null;

/** What the first run is made of, and who pays for each part of it. */
export function RunAbout({ run, agent }: { run: FirstRun; agent: FoundAgent }) {
  const { entry, rows } = run;
  const others = comparable(entry).map((s) => s.score);
  return (
    <>
      <p className="first-eval">
        {entry.description}
        {others.length > 1 &&
          ` Published scores go from ${rangeText([Math.min(...others), Math.max(...others)])}.`}
      </p>
      <dl className="first-pays">
        <Pays
          who={agent.name}
          row={rows.agent}
          instead={agent.type !== 'claude-code' && 'Its own code, on the account or key it uses'}
        />
        <Pays who="Grader" row={rows.grader} />
      </dl>
      {entry.note && <p className="add-note">{entry.note}</p>}
    </>
  );
}

function Pays({
  who,
  row,
  instead,
}: {
  who: string;
  row: ModelRow | null;
  instead?: string | false;
}) {
  if (!row) return null;
  return (
    <div>
      <dt>{who}</dt>
      <dd>{instead || (row.problem ?? `${row.name}${row.pays ? `, on ${row.pays}` : ''}`)}</dd>
    </div>
  );
}

/** Connecting a model, where the first run has none to grade it. */
export const Connect = ({ first: { props, run } }: { first: First }) =>
  run?.blocked && props.status ? (
    <div className="first-connect">
      <ConnectModel
        status={props.status}
        checking={props.checking}
        onCheck={props.onCheck}
        onPoll={props.onPoll}
        onChanged={props.onConnected}
        need={run.missing}
        heading="h3"
      />
    </div>
  ) : null;

export const tasksText = ({ tasks, entry }: FirstRun): string =>
  tasks === 'all' ? `all ${formatCount(entry.tasks)} tasks` : `${formatCount(tasks)} tasks`;

/** To the screen with every eval, size and model. */
export const EveryChoice = ({ first }: { first: First }) => (
  <button
    type="button"
    className="pill"
    onClick={() => {
      if (first.agent) first.props.onEveryChoice(first.agent.name, null);
    }}
  >
    Another eval
  </button>
);

/** A run that is going holds the next one back, and this shows it. */
export const Running = ({ first: { props } }: { first: First }) =>
  props.running ? (
    <button type="button" className="text-button" onClick={props.onShowRunning}>
      A run is still going
    </button>
  ) : null;

/** While it saves or asks, with a way to stop. */
export function Doing({ first }: { first: First }) {
  const name = first.agent?.name ?? '';
  return (
    <>
      <div className="indeterminate" aria-hidden="true" />
      <div className="setup-actions">
        <button type="button" className="pill" onClick={first.cancel}>
          Cancel
        </button>
        <span className="muted">
          {first.doing === 'save' ? `Saving ${name}` : `Waiting for ${name} to answer`}
        </span>
      </div>
    </>
  );
}

/** Where things are now, in a line for a screen reader. */
export function momentText({ moment, agent, asked, doing, options }: First): string {
  const name = agent?.name ?? '';
  if (doing === 'save') return `Saving ${name}`;
  if (doing === 'ask') return `Asking ${name} a question`;
  if (moment === 'found')
    return options.length > 1 ? `Found ${String(options.length)} agents` : `Found ${name}`;
  if (moment === 'unsure') return 'Nothing sure was found';
  if (asked && moment === 'ask') return `${name} didn't answer`;
  if (asked && moment === 'ready' && answered(asked)) return `${name} answered`;
  return '';
}

/**
 * Keeps the focus when the button that had it goes away with its moment: on to the heading of what is next, which is in
 * the element marked data-now.
 */
export function useFocusNext(screen: RefObject<HTMLElement | null>, now: string) {
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when what is next changes.
  useEffect(() => {
    // Nothing has it, or a heading that was given it here before.
    const held = document.activeElement;
    if (held !== document.body && !held?.matches('.first :is(h1, h2, h3)')) return;
    const next = screen.current?.querySelector<HTMLElement>(
      '[data-now] :is(h1, h2, h3), [data-now]:is(h1, h2, h3)',
    );
    if (!next) return;
    next.tabIndex = -1;
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: 'nearest' });
  }, [now]);
}
