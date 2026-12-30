import { type ReactNode, useEffect, useState } from 'react';
import type { FindResult, FoundAgent, Outcome } from '../shared/api';
import { AddHelp, MissingAgent } from './AddHelp';
import { AgentGroups, AgentWhere } from './AgentGroups';
import { agentGroups, toSaveAll } from './agent-groups';
import { canSave, type FindReason, refreshText } from './finding';
import { folderName } from './format';
import { FolderIcon } from './icons';
import { NothingSure, nothingSure } from './NothingSure';
import { Failure } from './ui';

interface Props {
  starting: boolean;
  repo: string | null;
  recent: string[];
  found: Outcome<FindResult> | null;
  finding: FindReason | null;
  onOpen: (repo: string) => void;
  onChoose: () => void;
  onFindAgain: () => void;
  onAdd: (names: string[]) => Promise<Outcome<null> | null>;
  onAgents: () => void;
  /** As for AddHelp. */
  onAccept?: (name: string) => void;
}

/** What is being looked for, and after a while, that it still is. */
export function Looking({
  children,
  afterMs = 10_000,
}: {
  children?: ReactNode;
  afterMs?: number;
}) {
  const [long, setLong] = useState(afterMs <= 0);
  useEffect(() => {
    const timer = setTimeout(() => {
      setLong(true);
    }, afterMs);
    return () => {
      clearTimeout(timer);
    };
  }, [afterMs]);
  return long ? 'Still looking. A big folder can take a few minutes.' : children;
}

/** What it means that no agents were found. */
export function NoAgents({ name }: { name: string }) {
  return (
    <>
      <h2>No agents found in {name}</h2>
      <p>
        An eval asks an AI agent questions and grades its answers, so a project with no agent in it
        has nothing to evaluate. gg-eval finds LangGraph, Deep Agents and Claude Code agents by
        itself. You can add any other agent that a Python function or a command can start, or that
        has a web address.
      </p>
    </>
  );
}

/** What has to happen before an eval can run: a folder, then an agent saved from it. One step at a time, in place. */
export function AgentSetup(props: Props) {
  const { repo, recent, found, finding, onChoose, onFindAgain } = props;

  if (props.starting) {
    return (
      <div className="setup">
        <div className="indeterminate" aria-hidden="true" />
      </div>
    );
  }
  if (repo === null) {
    return (
      <div className="setup">
        <h2>Where is your agent&apos;s code?</h2>
        <p>gg-eval looks through the folder for agents it can run. It only reads files.</p>
        <div className="setup-actions">
          <button type="button" className="go" onClick={onChoose}>
            Choose folder…
          </button>
          {recent.slice(0, 3).map((p) => (
            <button
              key={p}
              type="button"
              className="pill"
              title={p}
              onClick={() => {
                props.onOpen(p);
              }}
            >
              <FolderIcon />
              {folderName(p)}
            </button>
          ))}
        </div>
      </div>
    );
  }
  // Those found stay on the screen while the list is updated.
  if (found === null || (finding !== null && !(found.ok && found.value.found.length > 0))) {
    const changed = finding === 'saved' || finding === 'removed';
    return (
      <div className="setup" role="status">
        <h2>{changed ? refreshText(finding) : `Looking for agents in ${folderName(repo)}`}</h2>
        <p>
          <Looking key={repo}>
            {!changed && 'LangGraph, Deep Agents and Claude Code agents, so far.'}
          </Looking>
        </p>
        <div className="indeterminate" aria-hidden="true" />
      </div>
    );
  }
  if (!found.ok) {
    return (
      <div className="setup">
        <h2>Couldn&apos;t look through {folderName(repo)}</h2>
        <Failure outcome={found} />
        <div className="setup-actions">
          <button type="button" className="go" onClick={onFindAgain}>
            Look again
          </button>
        </div>
      </div>
    );
  }
  if (found.value.found.length === 0) {
    return (
      <div className="setup">
        <AddHelp
          repo={repo}
          help={found.value.help}
          others={found.value.listed.length > 0}
          onChoose={onChoose}
          onAccept={props.onAccept}
          more={
            <>
              <button type="button" className="text-button" onClick={onFindAgain}>
                Look again
              </button>
              <button type="button" className="text-button" onClick={props.onAgents}>
                What it looked at
              </button>
            </>
          }
        >
          <NoAgents name={folderName(repo)} />
        </AddHelp>
      </div>
    );
  }
  return <SaveAgents {...props} result={found.value} repo={repo} />;
}

function SaveAgents({
  result,
  repo,
  finding,
  onAdd,
}: Props & { result: FindResult; repo: string }) {
  const [adding, setAdding] = useState<string[]>([]);
  const [added, setAdded] = useState<string[]>([]);
  const [problem, setProblem] = useState<Outcome<null> | null>(null);
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const groups = agentGroups(result.found, folderName(repo));
  const all = toSaveAll(groups, toggled);
  const busy = adding.length > 0 || added.length > 0 || !canSave(finding);
  const add = async (names: string[]) => {
    setAdding(names);
    setProblem(null);
    const outcome = await onAdd(names);
    setAdding([]);
    if (outcome?.ok) setAdded(names);
    if (outcome && !outcome.ok) setProblem(outcome);
  };
  const row = (a: FoundAgent) => (
    <li key={a.name}>
      <button
        type="button"
        className="setup-agent"
        disabled={busy}
        onClick={() => void add([a.name])}
      >
        <span className="eval-row-text">
          <span className="eval-row-title">{a.name}</span>
          <AgentWhere agent={a} saved={false} />
        </span>
        <span className="setup-save">
          {adding.includes(a.name) ? 'Saving…' : added.includes(a.name) ? 'Saved' : 'Save'}
        </span>
      </button>
    </li>
  );
  const unsure = nothingSure(result);
  return (
    <div className="setup">
      {unsure && <NothingSure repo={repo} help={result.help} />}
      <h2>{unsure ? 'Is it one of these?' : 'Which of these is yours?'}</h2>
      <p role="status">
        {finding
          ? refreshText(finding)
          : `Found in ${folderName(repo)}. Saving one writes it to gg-eval.yaml there.`}
      </p>
      {problem && !problem.ok && <Failure outcome={problem} />}
      <AgentGroups
        groups={groups}
        toggled={toggled}
        onToggle={(key, open) => {
          setToggled((t) => ({ ...t, [key]: open }));
        }}
      >
        {(agents) => <ul className="setup-agents">{agents.map(row)}</ul>}
      </AgentGroups>
      {all.length > 1 && (
        <div className="setup-actions">
          <button
            type="button"
            className="pill"
            disabled={busy}
            onClick={() => void add(all.map((a) => a.name))}
          >
            Save all {all.length}
          </button>
        </div>
      )}
      {!unsure && <MissingAgent repo={repo} help={result.help} />}
    </div>
  );
}
