import { type ReactNode, useContext } from 'react';
import { AGENTS_FILE_URL, type AgentHelp, type LookProgress, type Proposal } from '../shared/api';
import { usableClis } from './cli-setup';
import { folderName } from './format';
import { ChevronIcon } from './icons';
import { claudeOn, claudeUses } from './models';
import { OtherAgentForm } from './OtherAgentForm';
import { AddHelpContext } from './proposal';
import { CopyButton, Failure, formatCount, LinkButton, Whole } from './ui';

interface Props {
  repo: string;
  /** The engine's own words for it. Null from an engine that doesn't have them. */
  help: AgentHelp | null;
  /** Whether gg-eval found or has other agents here, so that finding none is no reason to go elsewhere. */
  others?: boolean;
  /** What is said before anyone has looked, such as that nothing was found. */
  children?: ReactNode;
  onChoose?: () => void;
  /** What else the person can do from here, as text buttons. */
  more?: ReactNode;
  /** Hears the name of an agent that the person has saved here, or the first of several. */
  onAccept?: ((name: string) => void) | undefined;
}

/**
 * How to add an agent that gg-eval didn't find: have Claude Code look, a prompt for any coding agent, or by hand. Once
 * Claude Code has looked, what it found is here to read, and is saved only when the person says so.
 */
export function AddHelp({ repo, help, others = false, children, onChoose, more, onAccept }: Props) {
  const { looked, onLook, onCancel, onDismiss } = useContext(AddHelpContext);
  const name = folderName(repo);

  if (looked.at === 'looking')
    return (
      <div className="add-help" role="status">
        <h2>
          Claude Code is looking through <Whole>{name}</Whole>
        </h2>
        <p>It can take a few minutes. It only reads, and you see what it finds first.</p>
        {looked.progress && looked.progress.opened > 0 && (
          <p className="add-note look-progress">{lookText(looked.progress)}</p>
        )}
        <div className="indeterminate" aria-hidden="true" />
        <div className="setup-actions">
          <button type="button" className="pill" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
    );

  if (looked.at !== 'idle' && looked.outcome.ok) {
    const proposal = looked.outcome.value;
    if (proposal.agents.length > 0) return <Proposed proposal={proposal} onAccept={onAccept} />;
    return (
      <div className="add-help" role="status">
        <h2>
          Claude Code found no {others ? 'other ' : ''}agent in <Whole>{name}</Whole>
        </h2>
        <p>
          {proposal.reason}
          {!others && ' That leaves nothing here to evaluate.'}
        </p>
        <LeftOut proposal={proposal} />
        <div className="setup-actions">
          {onChoose && !others && (
            <button type="button" className="go" onClick={onChoose}>
              Choose another folder…
            </button>
          )}
          <button type="button" className="pill" onClick={onDismiss}>
            Add one another way
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="add-help">
      {children}
      {looked.at === 'done' && !looked.outcome.ok && (
        <>
          <Failure outcome={looked.outcome} />
          <button type="button" className="text-button add-dismiss" onClick={onDismiss}>
            Dismiss
          </button>
        </>
      )}
      <Ways name={name} help={help} onLook={onLook} again={looked.at === 'done'} />
      <div className="add-by">
        {help && (
          <details className="disclosure">
            <summary className="pill">
              Write it by hand
              <ChevronIcon />
            </summary>
            <div className="add-by-hand">
              <p>
                Put this in a file called <code>gg-eval.yaml</code> at the top of {name}, with your
                agent&apos;s own name and function. Then look again.
              </p>
              <pre className="code">{help.example}</pre>
              <p>
                <LinkButton href={AGENTS_FILE_URL}>Everything gg-eval.yaml can say</LinkButton>
              </p>
            </div>
          </details>
        )}
        <OtherAgentForm repo={repo} onSaved={onAccept} />
      </div>
      {(onChoose || more) && (
        <div className="add-more">
          {onChoose && (
            <button type="button" className="text-button" onClick={onChoose}>
              Choose another folder
            </button>
          )}
          {more}
        </div>
      )}
    </div>
  );
}

const lookText = ({ file, opened }: LookProgress): string =>
  `${formatCount(opened)} ${opened === 1 ? 'file' : 'files'} opened${file === null ? '' : `, now ${file}`}`;

function Ways({
  name,
  help,
  onLook,
  again,
}: {
  name: string;
  help: AgentHelp | null;
  onLook: () => void;
  again: boolean;
}) {
  const { status } = useContext(AddHelpContext);
  // While it isn't known yet, the engine says so if it can't.
  const clis = status?.ok ? usableClis(status.value.clis) : null;
  const canLook = clis === null || clis.includes('claude');
  return (
    <>
      <div className="setup-actions">
        {canLook && (
          <button type="button" className="go" onClick={onLook} aria-describedby="add-help-look">
            {again ? 'Ask Claude Code again' : 'Have Claude Code find it'}
          </button>
        )}
        {help && <CopyButton text={help.prompt} label="Copy prompt" />}
      </div>
      <p className="add-note" id="add-help-look">
        {canLook && (
          <>
            <strong>{claudeUses(status)}</strong>{' '}
          </>
        )}
        {canLook
          ? `Sends code from ${name}, with any key written in it, to your Claude Code, on ${claudeOn(null)}. It can only read, and you decide what is saved. `
          : clis?.includes('codex')
            ? "Codex can't be limited to reading files, so gg-eval doesn't start it for this. "
            : ''}
        {help &&
          (canLook
            ? 'Or give the prompt to any coding agent yourself.'
            : 'Give the prompt to a coding agent, such as Claude Code or Codex, in your project.')}
      </p>
    </>
  );
}

function Proposed({ proposal, onAccept }: { proposal: Proposal; onAccept: Props['onAccept'] }) {
  const { looked, saveError, onDismiss, onSave } = useContext(AddHelpContext);
  const saving = looked.at === 'saving';
  const many = proposal.agents.length > 1;
  return (
    <div className="add-help">
      <h2>Claude Code found {many ? `${String(proposal.agents.length)} agents` : 'an agent'}</h2>
      <p>{proposal.reason}</p>
      <LeftOut proposal={proposal} />
      <h3>To add to gg-eval.yaml</h3>
      <pre className="code">{proposal.addition}</pre>
      {proposal.file && (
        <>
          <h3>
            A new file, <code>{proposal.file.path}</code>
          </h3>
          <pre className="code">{proposal.file.text}</pre>
        </>
      )}
      <p className="add-note">
        Nothing is saved yet. Read it first: gg-eval runs this code when you start an eval.
      </p>
      {saveError && <Failure outcome={saveError} />}
      <div className="setup-actions">
        <button
          type="button"
          className="go"
          disabled={saving}
          onClick={() => {
            if (proposal.agents[0]) onAccept?.(proposal.agents[0].name);
            onSave();
          }}
        >
          {saving ? 'Saving…' : many ? 'Save them' : 'Save it'}
        </button>
        <button type="button" className="pill" disabled={saving} onClick={onDismiss}>
          Don&apos;t save
        </button>
      </div>
    </div>
  );
}

function LeftOut({ proposal }: { proposal: Proposal }) {
  return proposal.leftOut ? (
    <p className="add-note">There was too much code here for it to be given all of it.</p>
  ) : null;
}

/** The same help, folded away, where some agents were found and the person's own may not be one of them. */
export function MissingAgent({ repo, help, onAccept }: Pick<Props, 'repo' | 'help' | 'onAccept'>) {
  const { looked } = useContext(AddHelpContext);
  if (looked.at !== 'idle') return <AddHelp repo={repo} help={help} others onAccept={onAccept} />;
  return (
    <details className="disclosure">
      <summary className="pill">
        Is your agent missing?
        <ChevronIcon />
      </summary>
      <AddHelp repo={repo} help={help} others onAccept={onAccept}>
        <p>
          gg-eval finds LangGraph, Deep Agents and Claude Code agents by itself. You can add any
          other agent that a Python function or a command can start, or that has a web address.
        </p>
      </AddHelp>
    </details>
  );
}
