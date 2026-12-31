import { createContext, useCallback, useEffect, useRef, useState } from 'react';
import type { LookProgress, Outcome, Proposal, Status } from '../shared/api';
import { api } from './ui';

/** Where Claude Code's look for an agent in the open repository stands. */
export type Looked =
  | { at: 'idle' }
  | { at: 'looking'; progress?: LookProgress }
  | { at: 'done'; outcome: Outcome<Proposal> }
  | { at: 'saving'; outcome: Outcome<Proposal> };

export interface AddHelpState {
  status: Outcome<Status> | null;
  looked: Looked;
  /** Why the proposal couldn't be saved. */
  saveError: Extract<Outcome<never>, { ok: false }> | null;
  onLook: () => void;
  onCancel: () => void;
  /** Puts the proposal, or what went wrong, away. */
  onDismiss: () => void;
  onSave: () => void;
  /** Hears of an agent that the person typed, once it is saved. */
  onAdded: (repo: string, name: string) => void;
}

const IDLE: Looked = { at: 'idle' };

/** Shared by the Run and Agents screens, so that a look goes on, and its answer stays, when the person moves between them. */
export const AddHelpContext = createContext<AddHelpState>({
  status: null,
  looked: IDLE,
  saveError: null,
  onLook: () => {},
  onCancel: () => {},
  onDismiss: () => {},
  onSave: () => {},
  onAdded: () => {},
});

const failed = (err: unknown): Extract<Outcome<never>, { ok: false }> => ({
  ok: false,
  reason: 'engine',
  error: String(err),
});

/** What is left of a look once the agents are looked for again: a proposal that can still be saved, and no more. */
export const afterFinding = (looked: Looked): Looked =>
  looked.at === 'done' && !(looked.outcome.ok && looked.outcome.value.agents.length > 0)
    ? IDLE
    : looked;

export function useProposal(
  repo: string | null,
  status: Outcome<Status> | null,
  finding: boolean,
  {
    onSaved,
    onFailed,
  }: {
    onSaved: (repo: string, names: string[], typed: boolean) => void;
    onFailed: () => void;
  },
): AddHelpState {
  const [looked, setLooked] = useState<Looked>(IDLE);
  const [saveError, setSaveError] = useState<AddHelpState['saveError']>(null);
  // Counts the looks and the folders, so that an answer to one that is over is dropped.
  const turn = useRef(0);
  const then = useRef({ onSaved, onFailed });
  then.current = { onSaved, onFailed };

  // biome-ignore lint/correctness/useExhaustiveDependencies: what it holds is about one folder.
  useEffect(() => {
    turn.current += 1;
    setLooked(IDLE);
    setSaveError(null);
  }, [repo]);

  useEffect(() => {
    if (finding) setLooked(afterFinding);
  }, [finding]);

  const onDismiss = useCallback(() => {
    turn.current += 1;
    setLooked(IDLE);
    setSaveError(null);
  }, []);

  const onLook = useCallback(() => {
    if (repo === null) return;
    turn.current += 1;
    const mine = turn.current;
    setLooked({ at: 'looking' });
    setSaveError(null);
    const stop = api.onLookProgress((progress) => {
      if (turn.current === mine) setLooked({ at: 'looking', progress });
    });
    void api
      .propose(repo)
      .catch(failed)
      .then((outcome) => {
        stop();
        if (turn.current !== mine) return;
        setLooked(!outcome.ok && outcome.reason === 'cancelled' ? IDLE : { at: 'done', outcome });
        // It may have failed for a sign-in that expired.
        if (!outcome.ok) then.current.onFailed();
      });
  }, [repo]);

  const onCancel = useCallback(() => {
    onDismiss();
    void api.cancelPropose();
  }, [onDismiss]);

  const onSave = useCallback(() => {
    if (repo === null || looked.at !== 'done' || !looked.outcome.ok) return;
    const { outcome } = looked;
    if (outcome.value.id === null) return;
    const mine = turn.current;
    setLooked({ at: 'saving', outcome });
    setSaveError(null);
    void api
      .accept(repo, outcome.value.id)
      .catch(failed)
      .then((saved) => {
        if (saved.ok)
          then.current.onSaved(
            repo,
            outcome.value.agents.map((a) => a.name),
            false,
          );
        if (turn.current !== mine) return;
        setLooked(saved.ok ? IDLE : { at: 'done', outcome });
        if (!saved.ok) setSaveError(saved);
      });
  }, [repo, looked]);

  const onAdded = useCallback((folder: string, name: string) => {
    then.current.onSaved(folder, [name], true);
  }, []);

  return { status, looked, saveError, onLook, onCancel, onDismiss, onSave, onAdded };
}
