import { useEffect, useRef, useState } from 'react';
import type { Outcome, RunResult, ShareOptions, SharePreview } from '../shared/api';
import { folderName } from './format';
import { CheckIcon, CloseIcon } from './icons';
import { api, Failure, Message } from './ui';

/** What every shared result holds, in the words of the list the person sees before saving. */
export const ALWAYS_SHARED = [
  "The eval's name and version",
  "The agent's name and type",
  "The agent's model, if gg-eval knows it, and any other that it was put on",
  'The grader, or the model that played the customer',
  'When it ran, and how many tasks',
  'The score, and how many tasks ended each way',
  'Published scores, with their sources',
  "Each task's id and how it ended",
  'The version of gg-eval',
] as const;

export const NEVER_SHARED =
  "Never in it: the questions, the agent's answers and steps, error messages, file paths, local models' names, or your name.";

/** The button that opens the dialog, and the dialog: what goes in, the page itself, and saving it. */
export function ShareButton({ result, repo }: { result: RunResult; repo: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className="pill"
        onClick={() => {
          setOpen(true);
        }}
      >
        Share…
      </button>
      {open && (
        <ShareDialog
          result={result}
          repo={repo}
          onClose={() => {
            setOpen(false);
          }}
        />
      )}
    </>
  );
}

type Loaded<T> = Outcome<T> | 'loading';

/**
 * While a preview is being made or a page saved, nothing can change: a save writes the page shown, and the choices
 * stay the ones it was made with. Each save spends its preview, saved or not, and a new one is made after it.
 */
export function shareControls(
  preview: Loaded<SharePreview>,
  saved: Loaded<string | null> | null,
): { choose: boolean; save: boolean } {
  const busy = preview === 'loading' || saved === 'loading';
  return { choose: !busy, save: !busy && preview.ok };
}

/** Exported for the tests. */
export function ShareDialog({
  result,
  repo,
  onClose,
}: {
  result: RunResult;
  repo: string;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [options, setOptions] = useState<ShareOptions>({ repository: false });
  const [preview, setPreview] = useState<Loaded<SharePreview>>('loading');
  const [saved, setSaved] = useState<Loaded<string | null> | null>(null);

  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal();
  }, []);

  useEffect(() => {
    let current = true;
    setPreview('loading');
    void api.sharePreview(repo, result.log, options).then((outcome) => {
      if (current) setPreview(outcome);
    });
    return () => {
      current = false;
    };
  }, [repo, result.log, options]);

  const can = shareControls(preview, saved);
  const save = () => {
    if (preview === 'loading' || !preview.ok) return;
    setSaved('loading');
    void api.shareSave(preview.value.token).then((outcome) => {
      setSaved(outcome);
      // The same choices, as a new object: the save spent its preview, so a new one is made.
      setOptions((chosen) => ({ ...chosen }));
    });
  };

  return (
    <dialog
      ref={dialog}
      className="share-dialog"
      aria-labelledby="share-title"
      onClose={onClose}
      onCancel={onClose}
    >
      <header className="share-head">
        <h2 id="share-title">Share this result</h2>
        <button
          type="button"
          className="icon-button"
          aria-label="Close"
          onClick={() => dialog.current?.close()}
        >
          <CloseIcon />
        </button>
      </header>
      <div className="share-body">
        <section className="share-what" aria-labelledby="share-what-title">
          <h3 id="share-what-title">What goes in the file</h3>
          <ul className="share-list">
            {ALWAYS_SHARED.map((item) => (
              <li key={item}>
                <span className="share-tick" aria-hidden="true">
                  <CheckIcon />
                </span>
                {item}
              </li>
            ))}
          </ul>
          <label className="share-option">
            <input
              type="checkbox"
              checked={options.repository}
              disabled={!can.choose}
              onChange={(e) => {
                setSaved(null);
                setOptions({ ...options, repository: e.currentTarget.checked });
              }}
            />
            The repository&apos;s name, {folderName(repo)}
          </label>
          <p className="muted share-never">{NEVER_SHARED}</p>
        </section>
        <section className="share-preview" aria-labelledby="share-preview-title">
          <h3 id="share-preview-title">The file, as it will be saved</h3>
          {preview === 'loading' ? (
            <p className="muted" role="status">
              Making the file…
            </p>
          ) : preview.ok ? (
            // Sandboxed, with nothing allowed: the page has no scripts, and a link in it opens nothing.
            <iframe
              className="share-frame"
              title="The file, as it will be saved"
              sandbox=""
              srcDoc={preview.value.html}
            />
          ) : (
            <Failure outcome={preview} />
          )}
        </section>
      </div>
      <footer className="sheet-foot share-foot">
        <SaveState saved={saved} />
        <button type="button" className="pill" onClick={() => dialog.current?.close()}>
          Close
        </button>
        <button type="button" className="go" disabled={!can.save} onClick={save}>
          Save…
        </button>
      </footer>
    </dialog>
  );
}

function SaveState({ saved }: { saved: Loaded<string | null> | null }) {
  if (saved === null || saved === 'loading') return <span className="share-state" />;
  if (!saved.ok)
    return (
      <span className="share-state">
        <Failure outcome={saved} />
      </span>
    );
  return (
    <span className="share-state">
      {saved.value !== null && (
        <Message tone="info">
          <span>Saved as {saved.value}.</span>
        </Message>
      )}
    </span>
  );
}
