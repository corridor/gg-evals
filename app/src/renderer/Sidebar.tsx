import { type ReactNode, useState } from 'react';
import type { Outcome, Status } from '../shared/api';
import type { GgLoginService } from '../shared/gg-login';
import type { Section } from './App';
import { folderName, percent, scoreText, share, shortDate } from './format';
import { noScoreText } from './history';
import {
  AgentsIcon,
  ChevronIcon,
  CompareIcon,
  EvalsIcon,
  FolderIcon,
  Mark,
  OverviewIcon,
  RunIcon,
} from './icons';
import { LoginGuide } from './LoginGuide';
import { cliNames, loginReady, serviceTitle } from './login-steps';
import { Picker } from './Picker';
import { Popover } from './Popover';
import { at, band } from './published';
import { isShown, type RecentRun, type ShownRun } from './recent';
import { ThemeSwitch } from './ThemeSwitch';

const SECTIONS: { id: Section; label: string; icon: () => ReactNode }[] = [
  { id: 'run', label: 'Run', icon: RunIcon },
  { id: 'evals', label: 'Evals', icon: EvalsIcon },
  { id: 'agents', label: 'Agents', icon: AgentsIcon },
  { id: 'results', label: 'Results', icon: OverviewIcon },
];

const MAX_RECENT = 12;

interface Props {
  section: Section;
  onSection: (section: Section) => void;
  repo: string | null;
  recent: string[];
  onPick: (repo: string) => void;
  onChoose: () => void;
  agentCount: number;
  runs: RecentRun[];
  shown: ShownRun | null;
  onOpenRun: (run: ShownRun) => void;
  /** The run a finished one is compared with first, or null when there is none. */
  partnerOf: (log: string) => string | null;
  onCompare: (a: string, b: string) => void;
  titleOf: (evalId: string) => string;
  status: Outcome<Status> | null;
  checking: boolean;
  onCheck: () => void;
  onPoll: () => Promise<void>;
  loginStopped: boolean;
  service: GgLoginService;
  onRetryGgLogin: () => void;
}

export function Sidebar(props: Props) {
  const { section, onSection, agentCount, runs, shown, onOpenRun, titleOf } = props;
  // A run that didn't finish is kept nowhere else, so every one can be reached from here.
  const [all, setAll] = useState(false);
  const hidden = runs.length - MAX_RECENT;
  return (
    <aside className="sidebar">
      <div className="brand">
        <Mark />
        <span className="wordmark">gg-eval</span>
        <ThemeSwitch />
      </div>
      <nav aria-label="Sections" className="nav">
        {SECTIONS.map((s) => {
          const current = section === s.id && (s.id !== 'run' || shown === null);
          return (
            <button
              key={s.id}
              type="button"
              className={`nav-item${current ? ' active' : ''}`}
              aria-current={current ? 'page' : undefined}
              onClick={() => {
                onSection(s.id);
              }}
            >
              <s.icon />
              <span className="nav-label">{s.label}</span>
              {s.id === 'agents' && agentCount > 0 && (
                <span className="nav-count">{agentCount}</span>
              )}
            </button>
          );
        })}
      </nav>

      {runs.length > 0 && (
        <nav aria-label="Recent runs" className="recent">
          <h2 className="recent-title">Recent runs</h2>
          <ul>
            {runs.slice(0, all ? runs.length : MAX_RECENT).map((r) => {
              const current = section === 'run' && isShown(r, shown);
              const log = r.result?.log ?? null;
              const partner = log ? props.partnerOf(log) : null;
              return (
                <li key={r.key} className={`recent-item${log && partner ? ' has-compare' : ''}`}>
                  <button
                    type="button"
                    className={`recent-run${current ? ' active' : ''}`}
                    aria-current={current ? 'page' : undefined}
                    onClick={() => {
                      onOpenRun(r.open);
                    }}
                  >
                    <span className="recent-name">{titleOf(r.evalId)}</span>
                    <RecentScore run={r} />
                    <span className="recent-agent">
                      {r.agent}
                      {r.run && r.run.repo !== props.repo
                        ? ` in ${folderName(r.run.repo)}`
                        : `, ${shortDate(new Date(r.when).toISOString())}`}
                    </span>
                    <RecentRange run={r} />
                  </button>
                  {log && partner && (
                    <button
                      type="button"
                      className="recent-compare"
                      title="Compare with another run"
                      aria-label={`Compare ${titleOf(r.evalId)}, ${r.agent}, with another run`}
                      onClick={() => {
                        props.onCompare(log, partner);
                      }}
                    >
                      <CompareIcon />
                      Compare
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
          {hidden > 0 && (
            <button
              type="button"
              className="text-button recent-more"
              aria-expanded={all}
              onClick={() => {
                setAll(!all);
              }}
            >
              {all ? 'Show fewer' : `Show ${String(hidden)} more`}
            </button>
          )}
        </nav>
      )}

      <div className="sidebar-foot">
        <RepoPicker {...props} />
        {props.status && <LoginState {...props} status={props.status} />}
      </div>
    </aside>
  );
}

function RecentScore({ run }: { run: RecentRun }) {
  if (run.state === 'running' && run.run) {
    const { done, tasks } = run.run.progress;
    return (
      <span className="recent-score live">
        {tasks === null ? 'starting' : `${String(done)} of ${String(tasks)}`}
      </span>
    );
  }
  if (run.state === 'stopped') return <span className="recent-score quiet">stopped</span>;
  if (run.state === 'failed') return <span className="recent-score quiet">failed</span>;
  const scored = run.result ? share(run.result) : null;
  return scored === null ? (
    <span
      className="recent-score quiet"
      title={run.result ? noScoreText(run.result, run.run?.progress.done) : undefined}
    >
      no score
    </span>
  ) : (
    <span className="recent-score" title={run.result ? scoreText(run.result) : undefined}>
      {percent(scored)}
    </span>
  );
}

/** Where the score likely is, very small, so wide ranges and narrow ones tell apart at a glance. */
function RecentRange({ run }: { run: RecentRun }) {
  if (run.state === 'running' && run.run) {
    const { done, tasks } = run.run.progress;
    return (
      <span className="recent-range" aria-hidden="true">
        <span className="recent-band" style={{ left: 0, width: at(tasks ? done / tasks : 0) }} />
      </span>
    );
  }
  const scored = run.result ? share(run.result) : null;
  return (
    <span className="recent-range" aria-hidden="true">
      {run.result?.likely && <span className="recent-band" style={band(run.result.likely)} />}
      {scored !== null && <span className="recent-mark" style={{ left: at(scored) }} />}
    </span>
  );
}

const CHOOSE = ' choose';

function RepoPicker({ repo, recent, onPick, onChoose }: Props) {
  if (recent.length === 0) {
    return (
      <button type="button" className="foot-button" onClick={onChoose}>
        <FolderIcon />
        <span className="picker-label">Choose folder…</span>
      </button>
    );
  }
  return (
    <Picker
      name="Repository"
      label={repo === null ? 'Choose a repository' : folderName(repo)}
      className="foot-button"
      icon={<FolderIcon />}
      items={[
        ...recent.map((p) => ({ value: p, label: folderName(p), hint: p })),
        { value: CHOOSE, label: 'Choose folder…' },
      ]}
      selected={repo}
      searchable={recent.length > 6}
      onPick={(value) => {
        if (value === CHOOSE) onChoose();
        else if (value !== repo) onPick(value);
      }}
    />
  );
}

function loginText(status: Outcome<Status>, service: GgLoginService): string {
  if (!status.ok)
    return status.reason === 'uv-missing' ? 'uv is not installed' : "The engine didn't answer";
  const login = status.value.ggLogin;
  if (!login.running)
    return service.state === 'failed' ? "gg-login couldn't start" : 'Starting gg-login…';
  return loginReady(login) ? 'gg-login is running' : 'gg-login needs setting up';
}

/** gg-login's state in a line; its details, and the command that starts it, open from it. */
function LoginState({
  status,
  checking,
  onCheck,
  onPoll,
  loginStopped,
  service,
  onRetryGgLogin,
}: Props & {
  status: Outcome<Status>;
}) {
  const [open, setOpen] = useState(false);
  const on = status.ok && loginReady(status.value.ggLogin);
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      className="login"
      trigger={({ ref, ...rest }) => (
        <button {...rest} ref={ref} type="button" className="foot-button" aria-haspopup="dialog">
          <span className={`dot ${on ? 'dot-on' : 'dot-off'}`} aria-hidden="true" />
          <span className="picker-label" role="status">
            {checking ? 'Checking gg-login…' : loginText(status, service)}
          </span>
          <ChevronIcon />
        </button>
      )}
    >
      {on ? (
        <div className="guide">
          <p>
            <strong>{serviceTitle(status.value.ggLogin, service)}.</strong> Found{' '}
            {cliNames(status.value.ggLogin.clis)}.
          </p>
          <div className="guide-actions">
            <button type="button" className="pill" disabled={checking} onClick={onCheck}>
              {checking ? 'Checking…' : 'Check again'}
            </button>
          </div>
        </div>
      ) : (
        <LoginGuide
          status={status}
          service={service}
          onRetry={onRetryGgLogin}
          checking={checking}
          onCheck={onCheck}
          onPoll={onPoll}
          stopped={loginStopped}
        />
      )}
      {status.ok && <p className="engine-version">Engine {status.value.version}</p>}
    </Popover>
  );
}
