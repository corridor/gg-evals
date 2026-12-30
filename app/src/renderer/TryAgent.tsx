import { useContext, useState } from 'react';
import { type FoundAgent, MAX_QUESTION, type Outcome, type Tried } from '../shared/api';
import { useAsk } from './ask';
import { missingKeyText } from './ModelsSection';
import { claudeOn, claudeUses } from './models';
import { AddHelpContext } from './proposal';
import { Failure, Message } from './ui';

/** Asks a saved agent one question, so that the person sees it work before they run an eval on it. */
export function TryAgent({ repo, agent }: { repo: string; agent: FoundAgent }) {
  const [outcome, setOutcome] = useState<Outcome<Tried> | null>(null);
  const { asking, ask, cancel } = useAsk(repo);
  return (
    <section className="try-agent" aria-label="Ask it a question">
      <h2 className="page-section">Ask it a question</h2>
      <AskForm
        agent={agent}
        asking={asking}
        onAsk={(question) => {
          setOutcome(null);
          void ask(agent.name, question).then(setOutcome);
        }}
        onCancel={cancel}
      />
      {outcome && <AskedView outcome={outcome} />}
    </section>
  );
}

export function AskForm({
  agent,
  asking,
  main = false,
  onAsk,
  onCancel,
}: {
  agent: FoundAgent;
  asking: boolean;
  /** Whether asking is what the screen is for, and not one thing among others. */
  main?: boolean;
  onAsk: (question: string) => void;
  onCancel: () => void;
}) {
  const [question, setQuestion] = useState('');
  return (
    <>
      <form
        className="try-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (!asking) onAsk(question);
        }}
      >
        <input
          type="text"
          aria-label="Question"
          aria-describedby="try-note"
          placeholder={USUAL_QUESTION}
          maxLength={MAX_QUESTION}
          value={question}
          disabled={asking}
          onChange={(e) => {
            setQuestion(e.target.value);
          }}
        />
        {asking ? (
          <button type="button" className="pill" onClick={onCancel}>
            Cancel
          </button>
        ) : (
          <button type="submit" className={main ? 'go' : 'pill'}>
            Ask
          </button>
        )}
      </form>
      <MissingKeyNote agent={agent} />
      <p className="add-note" id="try-note">
        <AskCost agent={agent} />
      </p>
      {asking && (
        <div className="indeterminate" role="status" aria-label={`Asking ${agent.name}`} />
      )}
    </>
  );
}

/** What the engine asks when no question is typed, as it starts. */
export const USUAL_QUESTION = 'What can you help with?';

export const MissingKeyNote = ({ agent }: { agent: FoundAgent }) =>
  agent.missingKey ? (
    <p className="model-problem">
      {missingKeyText(agent.missingKey, "it won't be able to answer")}
    </p>
  ) : null;

/** What asking an agent runs, and who pays. */
export function AskCost({ agent }: { agent: Pick<FoundAgent, 'type' | 'model'> }) {
  const { status } = useContext(AddHelpContext);
  return agent.type === 'claude-code' ? (
    <>
      <strong>{claudeUses(status)}</strong> Runs your Claude Code in a copy of the project, on{' '}
      {claudeOn(agent.model)}.
    </>
  ) : (
    <>
      <strong>Runs your agent&apos;s own code</strong> on this computer, with the models and tools
      it uses, which can cost money.
    </>
  );
}

export const AskedView = ({ outcome }: { outcome: Outcome<Tried> }) =>
  outcome.ok ? <TriedView tried={outcome.value} /> : <Failure outcome={outcome} />;

/** The agent's answer, or why there is none. */
export function TriedView({ tried }: { tried: Tried }) {
  if (tried.answer === null)
    return (
      <Message>
        <div className="failure">
          <p>
            <strong>{tried.failure?.reason}</strong>
          </p>
          {tried.failure?.help && <p>{tried.failure.help}</p>}
          {tried.details && (
            <details>
              <summary>Full error</summary>
              <pre className="plain">{tried.details}</pre>
            </details>
          )}
        </div>
      </Message>
    );
  const by = tried.models.length > 0 ? ` by ${tried.models.join(', ')}` : '';
  return (
    <div className="sheet try-answer" role="status">
      <pre className="plain">{tried.answer}</pre>
      <p className="add-note">
        Answered in {tried.seconds.toFixed(1)} seconds{by}.
        {tried.cut && ' Only its start is shown.'}
      </p>
    </div>
  );
}
