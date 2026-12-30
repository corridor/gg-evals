import { useEffect, useRef, useState } from 'react';
import { folderName } from './format';
import { CheckIcon, ChevronIcon, CloseIcon, FolderIcon } from './icons';
import { Popover } from './Popover';
import { moveActive } from './popover-list';

interface Props {
  repo: string | null;
  recent: string[];
  onPick: (repo: string) => void;
  onChoose: () => void;
  onForget: (repo: string) => void;
  /** Back to the first screen, with no folder open. */
  onClose: () => void;
}

/** The folder that is open, over the ones opened before: to open one, take one off the list, or start again. */
export function FolderMenu(props: Props) {
  const { repo, recent, onChoose } = props;
  const [open, setOpen] = useState(false);
  if (recent.length === 0 && repo === null) {
    return (
      <button type="button" className="foot-button" onClick={onChoose}>
        <FolderIcon />
        <span className="picker-label">Choose folder…</span>
      </button>
    );
  }
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      className="picker"
      trigger={(trigger) => (
        <button
          {...trigger}
          type="button"
          className="foot-button"
          aria-haspopup="dialog"
          title={repo ?? undefined}
          aria-label={repo === null ? 'Folders' : `Folders: ${folderName(repo)} is open`}
        >
          <FolderIcon />
          <span className="picker-label">
            {repo === null ? 'Choose a folder' : folderName(repo)}
          </span>
          <ChevronIcon />
        </button>
      )}
    >
      <FolderList
        {...props}
        close={() => {
          setOpen(false);
        }}
      />
    </Popover>
  );
}

/** What the menu opens. Exported for the tests. */
export function FolderList({
  repo,
  recent,
  onPick,
  onChoose,
  onForget,
  onClose,
  close,
}: Props & { close: () => void }) {
  const list = useRef<HTMLDivElement>(null);
  // Also when a folder is removed, as the button that had the focus goes with it.
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the folders change.
  useEffect(() => {
    const el = list.current;
    if (el?.contains(document.activeElement)) return;
    (
      el?.querySelector<HTMLElement>('[aria-current="true"]') ??
      el?.querySelector<HTMLElement>('button')
    )?.focus();
  }, [recent]);
  const then = (act: () => void) => () => {
    close();
    act();
  };
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: the arrows move between its buttons.
    <div
      ref={list}
      onKeyDown={(e) => {
        const rows = [...(list.current?.querySelectorAll<HTMLElement>('.folder-pick') ?? [])];
        const to = moveActive(
          e.key,
          rows.indexOf(document.activeElement as HTMLElement),
          rows.length,
        );
        if (to === null) return;
        e.preventDefault();
        rows[to]?.focus();
      }}
    >
      {recent.length > 0 && (
        <>
          <ul className="folder-list" aria-label="Recent folders">
            {recent.map((p) => (
              <li key={p} className="folder-row">
                <button
                  type="button"
                  className="folder-pick"
                  aria-current={p === repo ? 'true' : undefined}
                  title={p}
                  onClick={then(() => {
                    if (p !== repo) onPick(p);
                  })}
                >
                  <span className="picker-tick">{p === repo && <CheckIcon />}</span>
                  <span className="picker-text">
                    <span className="picker-name">{folderName(p)}</span>
                    <span className="picker-hint">{p}</span>
                  </span>
                </button>
                <button
                  type="button"
                  className="icon-button"
                  aria-label={`Remove ${folderName(p)} from this list`}
                  title="Remove from this list"
                  onClick={() => {
                    // The one that is open closes, so there is nothing to stay here for.
                    if (p === repo) close();
                    onForget(p);
                  }}
                >
                  <CloseIcon />
                </button>
              </li>
            ))}
          </ul>
          <p className="folder-note">
            Removing one only takes it off this list. Its files and saved results stay in the
            folder.
          </p>
        </>
      )}
      <div className="picker-foot">
        <button type="button" className="picker-action" onClick={then(onChoose)}>
          Choose another folder…
        </button>
        {repo !== null && (
          <button type="button" className="picker-action" onClick={then(onClose)}>
            Close {folderName(repo)} and start again
          </button>
        )}
      </div>
    </div>
  );
}
