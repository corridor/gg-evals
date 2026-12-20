import type { ReactNode } from 'react';

/** The screen's one question. Its blanks are filled in to run it, and the card under it answers. */
export function Question({ agent, evalName }: { agent: ReactNode; evalName: ReactNode }) {
  return (
    <h1 className="question">
      <span className="question-line">
        <span>How does</span> {agent} <span>do</span>
      </span>{' '}
      <span className="question-line">
        <span>on</span> {evalName}
        <span className="question-end">?</span>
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
