import { type RefObject, useContext, useEffect, useState } from 'react';
import type { CatalogEntry, FoundAgent, Status, TaskCount } from '../../shared/api';
import { AddHelp, MissingAgent } from '../AddHelp';
import { AgentGroups, AgentWhere } from '../AgentGroups';
import { AgentSetup } from '../AgentSetup';
import { agentGroups } from '../agent-groups';
import { ConnectModel } from '../ConnectModel';
import { folderName, rangeText } from '../format';
import { CheckIcon, ChevronIcon, FrameworkIcon } from '../icons';
import { missingKeyText } from '../ModelsSection';
import type { ModelRow } from '../models';
import { AddHelpContext, afterFinding } from '../proposal';
import { comparable } from '../published';
import { Failure, formatCount, Whole } from '../ui';
import { type FirstRun, tasksOf } from './moments';
import type { First } from './use-first';

/** Reading the folder, that it couldn't be read, or that it has no agent: as on the screen with every choice. */
export const Reading = ({ first: { props, onAccept } }: { first: First }) => (
  <AgentSetup
    {...props}
    onOpen={props.onOpenRepo}
    onChoose={props.onChooseRepo}
    onFindAgain={props.onFindAgain}
    onAccept={onAccept}
  />
);

/** What to do when nothing sure was found, or what Claude Code makes of it. */
export function Unsure({ first }: { first: First }) {
  const { repo, found, onChooseRepo } = first.props;
  const { looked } = useContext(AddHelpContext);
  if (repo === null || !found?.ok) return null;
  const { help } = found.value;
  // With what Claude Code proposes, or while it looks, the others are out of the way.
  const idle = afterFinding(looked).at === 'idle';
  const any = found.value.found.length + found.value.listed.length > 0;
  return (
    <div className="setup">
      {idle && any ? (
        <AddHelp repo={repo} help={help} others onAccept={first.onAccept}>
          <p>gg-eval isn&apos;t sure which agent is yours.</p>
        </AddHelp>
      ) : (
        <AddHelp
          repo={repo}
          help={help}
          others={any}
          onChoose={onChooseRepo}
          onAccept={first.onAccept}
        />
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

/** The agent it is about, or the ones it could be. */
export function AgentOptions({ first }: { first: First }) {
  const { agent, options } = first;
  if (agent && options.length === 1) return <AgentLine agent={agent} saved={first.saved} />;
  return (
    <fieldset className="first-options" disabled={first.saving}>
      <legend className="visually-hidden">Which agent</legend>
      {options.map((a) => (
        <label key={a.name}>
          <input
            type="radio"
            name="first-agent"
            className="visually-hidden"
            checked={a.name === agent?.name}
            onChange={() => {
              first.pick(a.name);
            }}
          />
          <AgentLine
            agent={a}
            saved={first.props.found?.ok === true && first.props.found.value.listed.includes(a)}
          />
          <span className="first-tick" aria-hidden="true">
            {a.name === agent?.name && <CheckIcon />}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

const AgentLine = ({ agent, saved }: { agent: FoundAgent; saved: boolean }) => (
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
            {formatCount(first.others.length)} more that may not be yours
            <ChevronIcon />
          </summary>
          <Others first={first} />
        </details>
      )}
      <MissingAgent repo={repo} help={found.value.help} onAccept={first.onAccept} />
    </div>
  );
}

/** What the first run is made of, what it runs, and who pays for each part of it. */
export function RunAbout({
  run,
  agent,
  status,
}: {
  run: FirstRun;
  agent: FoundAgent;
  status: Status | null;
}) {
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
        <div>
          <dt>Agent</dt>
          <dd>
            {agent.type === 'claude-code' && rows.agent ? (
              <>Your Claude Code in a copy of the project: {onAccount(rows.agent)}</>
            ) : agent.runs && agent.type === 'command' ? (
              <>
                Starts <code>{agent.runs}</code> on this computer for each task. That can cost
                money.
              </>
            ) : agent.runs ? (
              <>
                Each question goes to <code>{agent.runs}</code>. That can cost money.
              </>
            ) : (
              <>
                <strong>Runs its own code</strong> on this computer. Its models and tools can cost
                money.
              </>
            )}
          </dd>
        </div>
        {rows.grader && (
          <div>
            <dt>Grader</dt>
            <dd>{onAccount(rows.grader)}</dd>
          </div>
        )}
        {entry.needs.length > 0 && (
          <div>
            <dt>Needs</dt>
            <dd>{entry.needs.join(', ')}</dd>
          </div>
        )}
      </dl>
      {agent.missingKey && (
        <p className="model-problem">{missingKeyText(agent.missingKey, status)}</p>
      )}
      {entry.note && <p className="add-note">{entry.note}</p>}
    </>
  );
}

const onAccount = ({ name, pays, problem }: ModelRow): string =>
  problem ?? `${name}${pays ? `, on ${pays}` : ''}`;

/** What comes between saving the agent and the run: the folder is read again, for what the agent runs on and lacks. */
export function Unlisted({ first: { moment, name, props } }: { first: First }) {
  if (moment === 'saved')
    return (
      <div role="status">
        <p>Checking its model and keys…</p>
        <div className="indeterminate" aria-hidden="true" />
      </div>
    );
  const { found } = props;
  return (
    <>
      <h3>
        Couldn&apos;t read <Whole>{name ?? ''}</Whole>
      </h3>
      {found && !found.ok && <Failure outcome={found} />}
      <div className="setup-actions">
        <button type="button" className="go" onClick={props.onFindAgain}>
          Try again
        </button>
      </div>
    </>
  );
}

/** How to connect a model, when the person asked for it, whatever step they are at. */
export const Guide = ({ first: { props } }: { first: First }) =>
  props.guideAsked && props.status ? (
    <div className="sheet first-guide">
      <ConnectModel
        status={props.status}
        checking={props.checking}
        onCheck={props.onCheck}
        onPoll={props.onPoll}
        onChanged={props.onConnected}
        onHide={() => {
          props.onGuideAsked(false);
        }}
      />
    </div>
  ) : null;

/** Connecting a model, where the first run has none to grade it. */
export const Connect = ({ first: { props, run } }: { first: First }) =>
  run?.connect && props.status && !props.guideAsked ? (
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

export function tasksText(tasks: TaskCount, entry: CatalogEntry | null): string {
  const count = entry ? tasksOf(entry, tasks) : tasks;
  if (count !== 'all') return `${formatCount(count)} ${count === 1 ? 'task' : 'tasks'}`;
  return entry ? `all ${formatCount(entry.tasks)} tasks` : 'all tasks';
}

/** Where things are now, in a line for a screen reader. */
export function momentText({ moment, name: known, saving, options, run }: First): string {
  const name = known ?? '';
  if (saving) return `Saving ${name}`;
  if (moment === 'found')
    return options.length > 1 ? `Found ${formatCount(options.length)} agents` : `Found ${name}`;
  if (moment === 'unlisted') return `Couldn't read ${name}`;
  if (moment === 'unsure') return 'Nothing sure was found';
  if (moment === 'ready')
    return `${name} is saved. Next, ${run ? run.entry.title : 'choose an eval'}`;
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
