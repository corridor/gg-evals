import { useContext, useEffect, useRef, useState } from 'react';
import { type FoundAgent, MAX_QUESTION, type Outcome, type Tried } from '../shared/api';
import { missingKeyText, ownModelOnKey } from './missing-key';
import { claudeOn, claudeUses } from './models';
import { AddHelpContext } from './proposal';
import { api, Failure, Message } from './ui';

/** Asks a saved agent one question, so that the person sees it work before they run an eval on it. */
export function TryAgent({ repo, agent }: { repo: string; agent: FoundAgent }) {
  const { status } = useContext(AddHelpContext);
  const known = status?.ok ? status.value : null;
  const onKey = ownModelOnKey(agent, known);
  const [question, setQuestion] = useState('');
  const [asking, setAsking] = useState(false);
  const [outcome, setOutcome] = useState<Outcome<Tried> | null>(null);
  // Counts the questions, so that an answer to one that was stopped is dropped.
  const turn = useRef(0);

  useEffect(
    () => () => {
      turn.current += 1;
      void api.cancelTry();
    },
    [],
  );

  const ask = () => {
    turn.current += 1;
    const mine = turn.current;
    setAsking(true);
    setOutcome(null);
    void api
      .tryAgent(repo, agent.name, question, onKey)
      .catch((err): Outcome<never> => ({ ok: false, reason: 'engine', error: String(err) }))
      .then((answer) => {
        if (turn.current !== mine) return;
        setAsking(false);
        if (answer.ok || answer.reason !== 'cancelled') setOutcome(answer);
      });
  };

  return (
    <section className="try-agent" aria-label="Ask it a question">
      <h2 className="page-section">Ask it a question</h2>
      <form
        className="try-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (!asking) ask();
        }}
      >
        <input
          type="text"
          aria-label="Question"
          aria-describedby="try-note"
          placeholder="What can you help with?"
          maxLength={MAX_QUESTION}
          value={question}
          disabled={asking}
          onChange={(e) => {
            setQuestion(e.target.value);
          }}
        />
        {asking ? (
          <button type="button" className="pill" onClick={() => void api.cancelTry()}>
            Cancel
          </button>
        ) : (
          <button type="submit" className="pill">
            Ask
          </button>
        )}
      </form>
      {agent.missingKey && onKey === null && (
        <p className="model-problem">{missingKeyText(agent.missingKey, known, { trying: true })}</p>
      )}
      <p className="add-note" id="try-note">
        {agent.type === 'claude-code' ? (
          <>
            <strong>{claudeUses(status)}</strong> Runs your Claude Code in a copy of the project, on{' '}
            {claudeOn(agent.model)}.
          </>
        ) : agent.type === 'http' ? (
          <>
            <strong>Sends your question to your agent&apos;s web address</strong>. Its models and
            tools can cost money.
          </>
        ) : (
          <>
            <strong>Runs your agent&apos;s own code</strong> on this computer. Its models and tools
            can cost money.
          </>
        )}
      </p>
      {asking && (
        <div className="indeterminate" role="status" aria-label={`Asking ${agent.name}`} />
      )}
      {outcome &&
        (outcome.ok ? <TriedView tried={outcome.value} /> : <Failure outcome={outcome} />)}
    </section>
  );
}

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
        {tried.cut && ' Only the start is shown.'}
      </p>
    </div>
  );
}
