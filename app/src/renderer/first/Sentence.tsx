import type { FoundAgent } from '../../shared/api';
import { folderName } from '../format';
import { ArrowIcon, ChevronIcon } from '../icons';
import { Question } from '../Question';
import { AskCost } from '../TryAgent';
import { answered, type FirstRun } from './moments';
import {
  AgentOptions,
  Answer,
  AskNote,
  AskQuestion,
  Connect,
  Doing,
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

/** Version A: the sentence, with one blank at a time, and a card that asks only for what goes in it. */
export function Sentence({ first }: { first: First }) {
  const { moment, agent, saved, run, props } = first;
  const evalName = moment === 'ready' && run ? run.entry.title : '';
  return (
    <>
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
          ) : agent && saved ? (
            <button
              type="button"
              className="blank filled"
              aria-label={`Agent: ${agent.name}. Choose another`}
              disabled={first.doing !== null}
              onClick={first.chooseAgain}
            >
              <span className="picker-label">{agent.name}</span>
              <ChevronIcon />
            </button>
          ) : (
            <span className={`blank${moment === 'found' ? ' first-maybe' : ''}`}>
              <span className="picker-label">
                {moment === 'found' && agent ? agent.name : 'your agent'}
              </span>
            </span>
          )
        }
        evalName={
          evalName && agent ? (
            <button
              type="button"
              className="blank filled"
              aria-label={`Eval: ${evalName}. Choose another`}
              onClick={() => {
                props.onEveryChoice(agent.name, null);
              }}
            >
              <span className="picker-label">{evalName}</span>
              <ChevronIcon />
            </button>
          ) : (
            <span className="first-later">an eval</span>
          )
        }
        names={{ agent: (moment === 'found' || saved) && agent ? agent.name : '', evalName }}
      />
      <div className="sheet" data-now="">
        <Card first={first} />
      </div>
    </>
  );
}

function Card({ first }: { first: First }) {
  const { moment, agent, saved, run, doing } = first;
  const repo = folderName(first.props.repo ?? '');
  if (moment === 'folder')
    return (
      <div className="setup">
        <h2>Start with the folder your agent is in</h2>
        <p>
          gg-eval looks through it for your agent, and only reads files. Next, your agent answers a
          few questions, and you see its score.
        </p>
        <FolderButtons first={first} />
      </div>
    );
  if (moment === 'unsure' || moment === 'helped')
    return (
      <Unsure
        first={first}
        proposed={(proposal, saving) => (
          <>
            <p className="add-note">
              Then asks {proposal.agents.length > 1 ? proposal.agents[0]?.name : 'it'} a question.{' '}
              {proposal.agents[0] && <AskCost agent={proposal.agents[0]} />}
            </p>
            <div className="setup-actions">
              <button
                type="button"
                className="go"
                disabled={saving}
                onClick={() => {
                  first.goWith(proposal, 'ask');
                }}
              >
                {saving
                  ? 'Saving…'
                  : proposal.agents.length > 1
                    ? `Save them and ask ${proposal.agents[0]?.name ?? ''} a question`
                    : 'Save it and ask a question'}
              </button>
              <DontSave disabled={saving} />
            </div>
          </>
        )}
      />
    );
  if (moment === 'found' && agent)
    return (
      <div className="setup">
        <h2>{first.options.length > 1 ? 'Which of these is yours?' : 'Is this your agent?'}</h2>
        <AgentOptions first={first} />
        <SaveProblem first={first} />
        {doing ? (
          <Doing first={first} />
        ) : (
          <>
            <div className="setup-actions">
              <button
                type="button"
                className="go"
                disabled={!first.canSave}
                onClick={() => {
                  first.go('ask');
                }}
              >
                {saved ? 'Ask it a question' : `Save ${agent.name} and ask it a question`}
              </button>
              <button
                type="button"
                className="pill"
                disabled={!first.canSave}
                onClick={() => {
                  first.skip();
                  first.go('save');
                }}
              >
                {saved ? 'Go on without asking' : 'Save without asking'}
              </button>
            </div>
            <AskNote agent={agent}>{!saved && `Adds it to gg-eval.yaml in ${repo}. `}</AskNote>
            <NotThisOne key={agent.name} first={first} />
          </>
        )}
      </div>
    );
  if (moment === 'ask' && agent) return <Ask first={first} agent={agent} />;
  if (moment === 'ready' && agent && run) return <Ready first={first} agent={agent} run={run} />;
  return <Reading first={first} />;
}

function Ask({ first, agent }: { first: First; agent: FoundAgent }) {
  const { asked, doing } = first;
  if (doing)
    return (
      <div className="setup">
        <h2>Asking {agent.name}</h2>
        <Doing first={first} />
      </div>
    );
  if (asked && !answered(asked))
    return (
      <div className="setup">
        <h2>{agent.name} didn&apos;t answer</h2>
        <Answer asked={asked} />
        <div className="setup-actions">
          <button
            type="button"
            className="go"
            onClick={() => {
              first.go('ask', asked.question);
            }}
          >
            Ask it again
          </button>
          <button type="button" className="pill" onClick={first.chooseAgain}>
            Choose another agent
          </button>
          <button type="button" className="text-button" onClick={first.skip}>
            Go on without an answer
          </button>
        </div>
        <p className="add-note">
          <AskCost agent={agent} />
        </p>
      </div>
    );
  return (
    <div className="setup">
      <h2>Ask {agent.name} a question</h2>
      <AskQuestion first={first} agent={agent} />
      <p className="first-skip">
        <button type="button" className="text-button" onClick={first.skip}>
          Go on without asking
        </button>
      </p>
    </div>
  );
}

function Ready({ first, agent, run }: { first: First; agent: FoundAgent; run: FirstRun }) {
  const { asked } = first;
  return (
    <>
      <div className="setup">
        {asked && answered(asked) && (
          <>
            <h2>{agent.name} answered</h2>
            <Answer asked={asked} />
          </>
        )}
        <h2>Next, a first run of {tasksText(run)}</h2>
        <RunAbout run={run} agent={agent} />
        <Connect first={first} />
      </div>
      <footer className="sheet-foot">
        <EveryChoice first={first} />
        <button type="button" className="pill" onClick={first.askAgain}>
          {asked ? 'Ask something else' : 'Ask it a question'}
        </button>
        <span className="sheet-wait">
          <Running first={first} />
        </span>
        <button type="button" className="go" disabled={!first.canStart} onClick={first.start}>
          Run {tasksText(run)}
          <ArrowIcon />
        </button>
      </footer>
    </>
  );
}
