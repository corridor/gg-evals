import { type ReactNode, useState } from 'react';
import type { Outcome, Status } from '../shared/api';
import type { Section } from './App';
import { folderName } from './format';
import { AgentsIcon, EvalsIcon, FolderIcon, OverviewIcon, RunIcon } from './icons';
import { CopyButton, UvLink } from './ui';

const SECTIONS: { id: Section; label: string; icon: () => ReactNode }[] = [
  { id: 'home', label: 'Overview', icon: OverviewIcon },
  { id: 'agents', label: 'Agents', icon: AgentsIcon },
  { id: 'evals', label: 'Evals', icon: EvalsIcon },
  { id: 'run', label: 'Run', icon: RunIcon },
];

interface Props {
  section: Section;
  onSection: (section: Section) => void;
  repo: string | null;
  recent: string[];
  onPick: (repo: string) => void;
  onChoose: () => void;
  agentCount: number;
  running: boolean;
  status: Outcome<Status> | null;
  onCheck: () => void;
}

export function Sidebar(props: Props) {
  const { section, onSection, agentCount, running } = props;
  return (
    <aside className="sidebar">
      <div className="wordmark">gg-eval</div>
      <RepoSwitcher {...props} />
      <nav aria-label="Sections" className="nav">
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            type="button"
            className={`nav-item${section === s.id ? ' active' : ''}`}
            aria-current={section === s.id ? 'page' : undefined}
            onClick={() => {
              onSection(s.id);
            }}
          >
            <s.icon />
            <span className="nav-label">{s.label}</span>
            {s.id === 'agents' && agentCount > 0 && <span className="count">{agentCount}</span>}
            {s.id === 'run' && running && <span className="count live">running</span>}
          </button>
        ))}
      </nav>
      <LoginPill status={props.status} onCheck={props.onCheck} />
    </aside>
  );
}

function RepoSwitcher({ repo, recent, onPick, onChoose }: Props) {
  return (
    <div className="repo">
      <label className="eyebrow" htmlFor="repo">
        Repository
      </label>
      {recent.length > 0 ? (
        <select
          id="repo"
          className="repo-select"
          value={repo ?? ''}
          title={repo ?? undefined}
          onChange={(e) => {
            onPick(e.target.value);
          }}
        >
          {repo === null && <option value="">Choose a repository</option>}
          {recent.map((p) => (
            <option key={p} value={p}>
              {folderName(p)} — {p}
            </option>
          ))}
        </select>
      ) : (
        <p id="repo" className="repo-none">
          None chosen yet
        </p>
      )}
      <button type="button" className="quiet repo-choose" onClick={onChoose}>
        <FolderIcon />
        Choose folder…
      </button>
    </div>
  );
}

const CLI_NAMES: Record<string, string> = { claude: 'Claude Code', codex: 'Codex' };

function found(clis: string[]): string {
  const names = clis.map((c) => CLI_NAMES[c] ?? c);
  if (names.length === 0) return 'Found neither Claude Code nor Codex.';
  return `Found ${names.join(' and ')}.`;
}

/** gg-login's state as a pill; its details, and the command that starts it, open from it. */
function LoginPill({ status, onCheck }: { status: Outcome<Status> | null; onCheck: () => void }) {
  const healthy = status === null || (status.ok && status.value.ggLogin.running);
  // Open by itself while something needs doing; the person can close it.
  const [open, setOpen] = useState<boolean | null>(null);
  const shown = open ?? !healthy;

  let tone = 'off';
  let title = 'Checking gg-login…';
  let body: ReactNode = null;
  if (status === null) {
    tone = 'wait';
  } else if (!status.ok) {
    title = status.reason === 'uv-missing' ? 'uv is not installed' : "The engine didn't answer";
    body = (
      <>
        <pre className="plain small-text">{status.error}</pre>
        {status.reason === 'uv-missing' && <UvLink />}
      </>
    );
  } else if (status.value.ggLogin.running) {
    tone = 'on';
    title = 'gg-login is running';
    body = <p className="muted small-text">{found(status.value.ggLogin.clis)}</p>;
  } else {
    title = "gg-login isn't running";
    const start = status.value.ggLogin.start;
    body = start ? (
      <>
        <p className="muted small-text">Start it in a terminal and leave it open:</p>
        <pre className="command">{start}</pre>
        <CopyButton text={start} label="Copy command" />
      </>
    ) : null;
  }

  return (
    <section className="login" aria-label="gg-login">
      {shown && status !== null && (
        <div className="login-panel" id="login-panel" aria-live="polite">
          {body}
          <div className="login-footer">
            <button type="button" className="small" onClick={onCheck}>
              Check again
            </button>
            {status.ok && <span className="muted small-text">Engine {status.value.version}</span>}
          </div>
        </div>
      )}
      <button
        type="button"
        className="pill login-pill"
        aria-expanded={shown}
        aria-controls="login-panel"
        disabled={status === null}
        onClick={() => {
          setOpen(!shown);
        }}
      >
        <span className={`dot dot-${tone}`} aria-hidden="true" />
        {title}
      </button>
    </section>
  );
}
