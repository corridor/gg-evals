import { type ReactNode, useContext } from 'react';
import { whatIs } from '../agent-groups';
import { folderName } from '../format';
import { ArrowIcon, CheckIcon } from '../icons';
import { AddHelpContext } from '../proposal';
import { answered } from './moments';
import {
  AgentOptions,
  Answer,
  AskQuestion,
  Connect,
  DontSave,
  EveryChoice,
  FolderButtons,
  NotThisOne,
  Reading,
  RunAbout,
  Running,
  SaveProblem,
  tasksText,
  Unsure,
} from './parts';
import type { First } from './use-first';

/** Version B: the four steps, all in view from the start, with what each one gave and a way to change it. */
export function Steps({ first }: { first: First }) {
  const { moment, agent, saved, asked, run, doing, props } = first;
  const { looked } = useContext(AddHelpContext);
  const repo = folderName(props.repo ?? '');
  const now =
    moment === 'starting' || moment === 'folder'
      ? 1
      : moment === 'ask'
        ? 3
        : moment === 'ready'
          ? 4
          : 2;
  const failed = asked !== null && !answered(asked);
  const proposed =
    looked.at === 'saving' ||
    (looked.at === 'done' && looked.outcome.ok && looked.outcome.value.agents.length === 1);
  const busy = doing !== null || looked.at === 'saving';
  const change = (say: string, what: string, onClick: () => void) => (
    <button
      type="button"
      className="pill"
      disabled={busy}
      aria-label={`${say}: ${what}`}
      onClick={onClick}
    >
      {say}
    </button>
  );
  return (
    <>
      <h1 className="question question-long">Try your agent on an eval</h1>
      <ol className="sheet first-steps">
        <Step
          n={1}
          now={now}
          title="Where is your agent?"
          got={<strong>{repo}</strong>}
          change={change('Change', 'the folder', props.onChooseRepo)}
        >
          {moment === 'starting' ? (
            <div className="indeterminate" aria-hidden="true" />
          ) : (
            <>
              <p className="first-step-say">
                Choose the folder with its code. gg-eval only reads the files in it.
              </p>
              <FolderButtons first={first} />
            </>
          )}
        </Step>
        <Step
          n={2}
          now={now}
          title={
            now === 2 && !proposed && (moment !== 'found' || first.options.length > 1)
              ? 'Which is your agent?'
              : 'Is this it?'
          }
          got={
            agent && (
              <>
                <strong>{agent.name}</strong>
                <span className="muted">{whatIs(agent, saved)}</span>
              </>
            )
          }
          change={change('Change', 'the agent', first.chooseAgain)}
        >
          {moment === 'found' && agent ? (
            <>
              <AgentOptions first={first} />
              <SaveProblem first={first} />
              <div className="setup-actions">
                <button
                  type="button"
                  className="go"
                  disabled={busy || !first.canSave}
                  onClick={() => {
                    first.go('save');
                  }}
                >
                  {doing === 'save'
                    ? 'Saving…'
                    : saved
                      ? `Go on with ${agent.name}`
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
            <Unsure
              first={first}
              proposed={(proposal, saving) => (
                <div className="setup-actions">
                  <button
                    type="button"
                    className="go"
                    disabled={saving}
                    onClick={() => {
                      first.goWith(proposal, 'save');
                    }}
                  >
                    {saving
                      ? 'Saving…'
                      : proposal.agents.length > 1
                        ? 'Yes, save them'
                        : 'Yes, save it'}
                  </button>
                  <DontSave disabled={saving} />
                </div>
              )}
            />
          ) : (
            <Reading first={first} />
          )}
        </Step>
        <Step
          n={3}
          now={now}
          title="Ask it something"
          got={
            asked && answered(asked) ? (
              <Answer asked={asked} />
            ) : (
              <span className="muted">{failed ? "It didn't answer." : 'Not asked.'}</span>
            )
          }
          change={change(asked ? 'Ask again' : 'Ask', 'the agent', first.askAgain)}
        >
          <p className="first-step-say">
            See that it works before a run. Type a question, or leave the usual one.
          </p>
          {agent && <AskQuestion first={first} agent={agent} />}
          {failed && doing === null && <Answer asked={asked} />}
          {doing === null && (
            <p className="first-skip">
              <button type="button" className="text-button" onClick={first.skip}>
                {failed ? 'Go on without an answer' : 'Skip this step'}
              </button>
            </p>
          )}
        </Step>
        <Step n={4} now={now} title={run ? `Run ${tasksText(run)}` : 'Run 5 tasks'}>
          {run && agent && (
            <>
              <h3>{run.entry.title}</h3>
              <RunAbout run={run} agent={agent} />
              <Connect first={first} />
              <div className="setup-actions">
                <button
                  type="button"
                  className="go"
                  disabled={!first.canStart}
                  onClick={first.start}
                >
                  Start
                  <ArrowIcon />
                </button>
                <EveryChoice first={first} />
                <Running first={first} />
              </div>
            </>
          )}
        </Step>
      </ol>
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
  children: ReactNode;
}) {
  const state = n < now ? 'done' : n === now ? 'now' : 'later';
  return (
    <li
      className={`first-step ${state}`}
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
