import type { ReactNode } from 'react';
import type { FoundAgent, Proposal } from '../../shared/api';
import { folderName, listOf } from '../format';
import { ArrowIcon, CheckIcon, CloseIcon } from '../icons';
import { AskCost, MissingKeyNote, USUAL_QUESTION } from '../TryAgent';
import { answered, type FirstRun, type Step, stepsLeft } from './moments';
import {
  AgentOptions,
  Answer,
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

/**
 * Version C: opening a folder gets a first run ready by reading alone, and one button does all of it. What it does, what
 * runs and who pays is on the screen before, and the same list says how far it is after.
 */
export function Straight({ first }: { first: First }) {
  const { moment, agent, asked, doing } = first;
  const ready = (moment === 'found' || moment === 'ask' || moment === 'ready') && agent;
  const failed = moment === 'ask' && asked !== null && !answered(asked) && doing === null;
  const title = !ready
    ? 'See how your agent does'
    : doing
      ? `Trying ${agent.name}`
      : failed
        ? `${agent.name} didn't answer`
        : `${agent.name} is ready to try`;
  return (
    <>
      <h1 className="question question-long" data-now={ready ? '' : undefined}>
        {title}
      </h1>
      {moment === 'folder' ? (
        <div className="first-open" data-now="">
          <p>
            Choose the folder with its code. gg-eval finds the agent and gets a first run ready, by
            reading files only. You see what it will run, and who pays, before it runs anything.
          </p>
          <FolderButtons first={first} />
        </div>
      ) : ready ? (
        <Ready first={first} agent={agent} failed={failed} />
      ) : (
        <div className="sheet" data-now="">
          {moment === 'unsure' || moment === 'helped' ? (
            <Unsure
              first={first}
              proposed={(proposal, saving) => {
                const [found] = proposal.agents;
                if (!found) return null;
                const run = first.runOf(found);
                return (
                  <div className="first-then">
                    <h3>What the button does</h3>
                    <Plan first={first} agent={found} run={run} saved={false} proposal={proposal} />
                    <div className="setup-actions">
                      <button
                        type="button"
                        className="go"
                        disabled={saving}
                        onClick={() => {
                          first.goWith(proposal, canRun(first, run) ? 'run' : 'ask');
                        }}
                      >
                        {saving
                          ? 'Saving…'
                          : buttonText(
                              ['save', 'ask', ...(canRun(first, run) ? ['run' as const] : [])],
                              run,
                            )}
                        <ArrowIcon />
                      </button>
                      <DontSave disabled={saving} />
                    </div>
                  </div>
                );
              }}
            />
          ) : (
            <Reading first={first} />
          )}
        </div>
      )}
    </>
  );
}

const canRun = (first: First, run: FirstRun | null): boolean =>
  run !== null && !run.blocked && !first.props.running;

/** "Save, ask and run 5 tasks": all that the button does, and nothing else. */
function buttonText(steps: Step[], run: FirstRun | null): string {
  const words = steps.map((s) => (s === 'run' && run ? `run ${tasksText(run)}` : s));
  const text = listOf(words, 'and');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function Ready({ first, agent, failed }: { first: First; agent: FoundAgent; failed: boolean }) {
  const { saved, run, moment, doing, asked } = first;
  const until = canRun(first, run) ? 'run' : 'ask';
  const steps: Step[] = moment === 'ready' ? ['run'] : stepsLeft(saved, false, until);
  return (
    <div className="sheet">
      <div className="setup">
        {moment === 'found' && !doing && <AgentOptions first={first} />}
        <SaveProblem first={first} />
        <Plan first={first} agent={agent} run={run} saved={saved} />
        <Connect first={first} />
        {moment === 'found' && !doing && <NotThisOne key={agent.name} first={first} />}
      </div>
      <footer className="sheet-foot">
        {doing ? (
          <>
            <span className="sheet-wait" />
            <button type="button" className="pill" onClick={first.cancel}>
              Cancel
            </button>
          </>
        ) : (
          <>
            {saved && (
              <button type="button" className="pill" onClick={first.chooseAgain}>
                Another agent
              </button>
            )}
            {saved && !failed && <EveryChoice first={first} />}
            {failed && (
              <button type="button" className="text-button" onClick={first.skip}>
                Go on without an answer
              </button>
            )}
            {!saved && (
              <button
                type="button"
                className="pill"
                disabled={!first.canSave}
                onClick={() => {
                  first.go('save');
                }}
              >
                Only save it
              </button>
            )}
            <span className="sheet-wait">
              <Running first={first} />
            </span>
            <button
              type="button"
              className="go"
              disabled={moment === 'ready' ? !first.canStart : !first.canSave}
              onClick={() => {
                if (moment === 'ready') first.start();
                else first.go(until, asked?.question);
              }}
            >
              {buttonText(steps, run)}
              <ArrowIcon />
            </button>
          </>
        )}
      </footer>
    </div>
  );
}

/** What the one button does, in order, with what each part runs and who pays, and how far it is. */
function Plan({
  first,
  agent,
  run,
  saved,
  proposal,
}: {
  first: First;
  agent: FoundAgent;
  run: FirstRun | null;
  saved: boolean;
  /** What Claude Code proposed, which is saved whole. */
  proposal?: Proposal;
}) {
  const { doing, moment } = first;
  const repo = folderName(first.props.repo ?? '');
  const asked = saved && doing === null ? first.asked : null;
  const done = asked !== null && answered(asked);
  // The person went on without an answer.
  const skipped = moment === 'ready' && !done;
  const names = (proposal?.agents ?? [agent]).map((a) => a.name);
  const file = proposal?.file ? `, and writes ${proposal.file.path},` : '';
  const adds = `Adds ${listOf(names, 'and')} to gg-eval.yaml${file} in ${repo}.`;
  const condition =
    run?.blocked && first.props.status?.ok
      ? ', once a model is connected'
      : done || skipped
        ? ''
        : ', if it answers';
  return (
    <ol className="first-plan">
      <Part
        n={1}
        state={saved ? 'done' : doing === 'save' ? 'now' : 'later'}
        title={saved ? 'Saved' : names.length > 1 ? 'Save them' : 'Save it'}
      >
        <p className="first-part-say">
          {saved ? `${agent.name} is in gg-eval.yaml in ${repo}.` : adds}
        </p>
      </Part>
      <Part
        n={2}
        state={doing === 'ask' ? 'now' : done ? 'done' : asked ? 'failed' : 'later'}
        title={
          done
            ? 'It answered a question'
            : asked
              ? "It didn't answer"
              : skipped
                ? 'No question asked'
                : `Ask ${names.length > 1 ? agent.name : 'it'} one question`
        }
      >
        {asked && <Answer asked={asked} />}
        {!asked && !skipped && (
          <>
            <p className="first-part-say">
              &ldquo;{USUAL_QUESTION}&rdquo; <AskCost agent={agent} />
            </p>
            <MissingKeyNote agent={agent} />
          </>
        )}
        {asked && !done && !skipped && (
          <p className="add-note">
            Asking again: <AskCost agent={agent} />
          </p>
        )}
      </Part>
      {run && (
        <Part n={3} state="later" title={`Run ${tasksText(run)} of ${run.entry.title}${condition}`}>
          <RunAbout run={run} agent={agent} />
        </Part>
      )}
    </ol>
  );
}

function Part({
  n,
  state,
  title,
  children,
}: {
  n: number;
  state: 'later' | 'now' | 'done' | 'failed';
  title: string;
  children: ReactNode;
}) {
  return (
    <li className="first-part" aria-current={state === 'now' ? 'step' : undefined}>
      <span className={`step-mark first-mark ${state}`}>
        {state === 'done' ? <CheckIcon /> : state === 'failed' ? <CloseIcon /> : n}
      </span>
      <div>
        <h2 className="first-part-title">{title}</h2>
        {children}
        {state === 'now' && <div className="indeterminate" aria-hidden="true" />}
      </div>
    </li>
  );
}
