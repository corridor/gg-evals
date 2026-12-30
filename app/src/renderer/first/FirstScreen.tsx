import { useRef } from 'react';
import { type Asked, answered } from './moments';
import { Answer, momentText, useFocusNext } from './parts';
import { Sentence } from './Sentence';
import { Steps } from './Steps';
import { Straight } from './Straight';
import { type FirstProps, useFirst } from './use-first';
import type { FirstVersion } from './version';
import './first.css';

const SCREENS = { a: Sentence, b: Steps, c: Straight };

/** The Run screen until the first run in a folder, in one of three versions to choose from. */
export function FirstScreen({ version, ...props }: FirstProps & { version: FirstVersion }) {
  const first = useFirst(props);
  const screen = useRef<HTMLDivElement>(null);
  useFocusNext(screen, `${first.moment} ${first.doing ?? ''}`);
  const Screen = SCREENS[version];
  return (
    <div ref={screen} className={`first first-${version}`}>
      <Screen first={first} />
      <p className="visually-hidden" role="status">
        {momentText(first)}
      </p>
    </div>
  );
}

/** Under a first run that went straight on from the question: what the agent answered, which was shown nowhere else. */
export const AnsweredFirst = ({ agent, asked }: { agent: string; asked: Asked | null }) =>
  asked && answered(asked) ? (
    <section className="first first-before" aria-label="The question before the run">
      <h2 className="page-section">Before the run, {agent} was asked a question</h2>
      <Answer asked={asked} />
    </section>
  ) : null;
