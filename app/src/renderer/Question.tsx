import type { ReactNode } from 'react';

// Past these, the words don't fit beside the name at the heading's full size.
const LONG_AGENT = 12;
const LONG_EVAL = 19;

/**
 * The screen's one question. Its blanks are filled in to run it, and the card under it answers. `names` are the words
 * in the blanks: with a long one, the type is smaller and wraps between them, so that the whole name shows.
 */
export function Question({
  agent,
  evalName,
  names,
}: {
  agent: ReactNode;
  evalName: ReactNode;
  names: { agent: string; evalName: string };
}) {
  const long = names.agent.length > LONG_AGENT || names.evalName.length > LONG_EVAL;
  return (
    <h1 className={`question${long ? ' question-long' : ''}`}>
      <span className="question-line">
        <span className="question-word">How does</span> {agent}{' '}
        <span className="question-word">do</span>
      </span>{' '}
      <span className="question-line">
        <span className="question-word">on</span>{' '}
        <span className="question-last">
          {evalName}
          <span className="question-word">?</span>
        </span>
      </span>
    </h1>
  );
}

/** A blank already filled in, in a run's question. */
export const Filled = ({ children }: { children: string }) => (
  <span className="blank filled fixed" title={children}>
    <span className="picker-label">{children}</span>
  </span>
);
