import { useCallback, useEffect, useState } from 'react';
import type { CatalogEntry, ContainerCheck, Notice, Outcome, TaskCount } from '../shared/api';
import { api, formatCount, Message } from './ui';

/** What to know before a run of an eval in containers starts, asked of the engine again for each eval and folder. */
export function BeforeRun({
  entry,
  repo,
  tasks,
}: {
  entry: CatalogEntry;
  repo: string;
  tasks: TaskCount;
}) {
  const [check, setCheck] = useState<Outcome<ContainerCheck> | null>(null);
  const ask = useCallback(() => {
    let current = true;
    setCheck(null);
    void api.checkContainers(repo, entry.id).then((outcome) => {
      if (current) setCheck(outcome);
    });
    return () => {
      current = false;
    };
  }, [repo, entry.id]);
  useEffect(ask, [ask]);
  return <BeforeRunNotes entry={entry} tasks={tasks} check={check} onAgain={ask} />;
}

const plural = (n: number): string => `${formatCount(n)} ${n === 1 ? 'task' : 'tasks'}`;

/** A size as an estimate deserves: 3.3 GB, 65 GB. */
const gigabytes = (n: number): string => `${n < 10 ? String(n) : String(Math.round(n))} GB`;

/** A line for each thing, with the reasons folded. `check` is null while the engine is asked. Exported for the tests. */
export function BeforeRunNotes({
  entry,
  tasks,
  check,
  onAgain,
}: {
  entry: CatalogEntry;
  tasks: TaskCount;
  check: Outcome<ContainerCheck> | null;
  onAgain: () => void;
}) {
  const count = tasks === 'all' ? entry.tasks : tasks;
  const found = check?.ok ? check.value : null;
  const [first, ...others] = found?.cantRun.filter((t) => t.place <= count) ?? [];
  const download = found?.downloadGb[count - 1];
  const disk = found?.diskGb[count - 1] ?? 0;
  const reasons = [found?.emulated, entry.beforeRun].filter((n): n is Notice => n != null);
  // The engine says these again if the person starts the run all the same, before anything is downloaded or billed.
  const wrong = first !== undefined || (found?.problems.length ?? 0) > 0 || check?.ok === false;
  return (
    <section className="before-run" aria-label="Before you start">
      {wrong && (
        <Message tone="error">
          {check?.ok === false && <pre className="plain">{check.error}</pre>}
          {found?.problems.map((p) => (
            <p key={p}>{p}</p>
          ))}
          {first && (
            <p>
              {found?.fits
                ? `This computer can run ${plural(found.fits)} at most, not ${formatCount(count)}: `
                : "This computer can't run even the first task: "}
              <code>{first.task}</code> {first.why}.
              {others.length > 0 &&
                ` ${plural(others.length)} more ${others.length === 1 ? 'asks' : 'ask'} for too much as well.`}
            </p>
          )}
          <button type="button" className="pill" onClick={onAgain}>
            Check again
          </button>
        </Message>
      )}
      <ul className="before-run-notes">
        {check === null && <li role="status">Checking what this computer can run…</li>}
        {found && (
          <li>
            {download !== undefined
              ? `Up to about ${gigabytes(download)} to download the first time, and up to ${String(found.hours)} hours for each task.`
              : `Each task can take up to ${String(found.hours)} hours.`}
          </li>
        )}
        {found && count > 1 && found.atOnce[count - 1] === 1 && (
          <li>
            {`Docker here has room for one task at a time, so ${plural(count)} can take very long: up to ${formatCount(count * found.hours)} hours.`}
          </li>
        )}
        {found && disk > found.freeGb && (
          <li>
            {`The unpacked images and the running tasks can take an estimated ${gigabytes(disk)}, and the disk that this repository is on has ${gigabytes(found.freeGb)} free. Docker may keep them on another disk.`}
          </li>
        )}
        {reasons.map((n) => (
          <li key={n.what}>{n.what}</li>
        ))}
      </ul>
      {reasons.length > 0 && (
        <details className="before-run-why">
          <summary className="folded-summary">Why</summary>
          {reasons.map((n) => (
            <p key={n.why} className="folded-text">
              {n.why}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
