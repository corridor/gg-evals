import { useCallback, useEffect, useRef, useState } from 'react';
import type { Outcome, Tried } from '../shared/api';
import { api, failed } from './ui';

/** Asks a saved agent one question at a time. Leaving the screen stops it. */
export function useAsk(repo: string | null) {
  const [asking, setAsking] = useState(false);
  // Counts the questions, so that an answer to one that was stopped is dropped.
  const turn = useRef(0);

  useEffect(
    () => () => {
      turn.current += 1;
      void api.cancelTry();
    },
    [],
  );

  /** Null when it was stopped. */
  const ask = useCallback(
    async (agent: string, question: string): Promise<Outcome<Tried> | null> => {
      if (repo === null) return null;
      turn.current += 1;
      const mine = turn.current;
      setAsking(true);
      const outcome = await api.tryAgent(repo, agent, question).catch(failed);
      if (turn.current !== mine) return null;
      setAsking(false);
      return !outcome.ok && outcome.reason === 'cancelled' ? null : outcome;
    },
    [repo],
  );

  return { asking, ask, cancel: useCallback(() => void api.cancelTry(), []) };
}
