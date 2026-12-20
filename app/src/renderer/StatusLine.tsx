import type { ReactNode } from 'react';
import type { Outcome, Status } from '../shared/api';
import { CopyButton, UvLink } from './ui';

const CLI_NAMES: Record<string, string> = { claude: 'Claude Code', codex: 'Codex' };

function found(clis: string[]): string {
  const names = clis.map((c) => CLI_NAMES[c] ?? c);
  if (names.length === 0) return 'Found neither Claude Code nor Codex.';
  return `Found ${names.join(' and ')}.`;
}

export function StatusLine({
  status,
  onCheck,
}: {
  status: Outcome<Status> | null;
  onCheck: () => void;
}) {
  let body: ReactNode;
  if (status === null) {
    body = <p className="muted">Checking gg-login…</p>;
  } else if (!status.ok) {
    body = (
      <>
        <p className="status-title">
          <span className="dot dot-off" aria-hidden="true" />
          {status.reason === 'uv-missing' ? 'uv is not installed' : "The engine didn't answer"}
        </p>
        <pre className="plain small-text">{status.error}</pre>
        {status.reason === 'uv-missing' && <UvLink />}
      </>
    );
  } else if (status.value.ggLogin.running) {
    body = (
      <>
        <p className="status-title">
          <span className="dot dot-on" aria-hidden="true" />
          gg-login is running
        </p>
        <p className="muted small-text">{found(status.value.ggLogin.clis)}</p>
      </>
    );
  } else {
    const start = status.value.ggLogin.start;
    body = (
      <>
        <p className="status-title">
          <span className="dot dot-off" aria-hidden="true" />
          gg-login isn't running
        </p>
        {start && (
          <>
            <p className="muted small-text">Start it in a terminal:</p>
            <pre className="command">{start}</pre>
            <CopyButton text={start} label="Copy command" />
          </>
        )}
      </>
    );
  }

  return (
    <section className="status" aria-label="gg-login" aria-live="polite">
      {body}
      <div className="status-footer">
        <button type="button" className="small" onClick={onCheck} disabled={status === null}>
          Check again
        </button>
        {status?.ok && <span className="muted small-text">Engine {status.value.version}</span>}
      </div>
    </section>
  );
}
