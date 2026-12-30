import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { CloseIcon } from './icons';

const STEPS: { title: string; text: string }[] = [
  {
    title: 'Task',
    text: 'An eval is a list of tasks. Each one is a question or a job, the same for everyone.',
  },
  { title: 'Answer', text: 'Your agent gets each task and works on it alone.' },
  {
    title: 'Grade',
    text: "A grader, which is another model, marks each answer right or wrong. Some evals check the agent's work themselves.",
  },
  { title: 'Score', text: 'The share of tasks it got right.' },
  {
    title: 'Range',
    text: 'A few tasks can be lucky or unlucky. The range is where the score would likely be on all of them, and more tasks narrow it.',
  },
];

/** The words that open the explanation of how an eval works, for where one of its terms first matters. */
export function HowItWorks() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <HowButton
        onOpen={() => {
          setOpen(true);
        }}
      />
      {/* Out of the paragraph these words are in, which can't hold a dialog. */}
      {open &&
        createPortal(
          <HowDialog
            onClose={() => {
              setOpen(false);
            }}
          />,
          document.body,
        )}
    </>
  );
}

/** Opens it from words that may go while it is read, so whoever shows them keeps the dialog. */
export function HowButton({ onOpen }: { onOpen: () => void }) {
  return (
    <button type="button" className="text-button how-open" aria-haspopup="dialog" onClick={onOpen}>
      How an eval works
    </button>
  );
}

export function HowDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="share-dialog how-dialog"
      aria-labelledby="how-title"
      onClose={onClose}
      onCancel={onClose}
    >
      <header className="share-head">
        <h2 id="how-title">How an eval works</h2>
        <button
          type="button"
          className="icon-button"
          aria-label="Close"
          onClick={() => dialog.current?.close()}
        >
          <CloseIcon />
        </button>
      </header>
      <div className="how-body">
        <ol className="how-steps">
          {STEPS.map((s) => (
            <li key={s.title}>
              <h3>{s.title}</h3>
              <p>{s.text}</p>
            </li>
          ))}
        </ol>
        <RangeKey />
        <p className="muted">
          Published scores are other people&apos;s, each from its own setup. They are never part of
          your run.
        </p>
      </div>
    </dialog>
  );
}

/** What each mark on a range bar is, drawn as it is there. */
export function RangeKey({ before = false }: { before?: boolean }) {
  return (
    <ul className="range-key">
      <li>
        <span className="key-band" aria-hidden="true" />
        your run&apos;s likely range on the whole eval
      </li>
      <li>
        <span className="key-mark" aria-hidden="true" />
        what it scored
      </li>
      {before && (
        <li>
          <span className="key-before" aria-hidden="true" />
          the run before
        </li>
      )}
      <li>
        <span className="key-published" aria-hidden="true" />
        others&apos; published scores
      </li>
    </ul>
  );
}
