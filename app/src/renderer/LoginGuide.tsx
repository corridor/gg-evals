import type { Outcome, Status } from '../shared/api';
import { CopyButton, Failure } from './ui';

interface Props {
  status: Outcome<Status>;
  checking: boolean;
  onCheck: () => void;
}

/** What to do about gg-login, or about an engine that doesn't answer, where the person needs it. */
export function LoginGuide({ status, checking, onCheck }: Props) {
  if (status.ok && status.value.ggLogin.running) return null;
  const again = (
    <button type="button" className="pill" disabled={checking} onClick={onCheck}>
      {checking ? 'Checking…' : 'Check again'}
    </button>
  );
  if (!status.ok) {
    return (
      <div className="guide">
        <Failure outcome={status} />
        {again}
      </div>
    );
  }
  const { start } = status.value.ggLogin;
  return (
    <div className="guide">
      <p>
        <strong>gg-login isn&apos;t running.</strong> Suggesting and running evals need it.
        {start && ' Start it in a terminal and leave it open:'}
      </p>
      {start && <pre className="command">{start}</pre>}
      <div className="guide-actions">
        {start && <CopyButton text={start} label="Copy command" />}
        {again}
      </div>
    </div>
  );
}
