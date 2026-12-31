import { type ReactNode, useState } from 'react';
import type { Outcome, Status } from '../shared/api';
import { goingOn, otherModelOf, shortModel } from '../shared/other-model';
import type { Section } from './App';
import { ConnectDialog } from './ConnectModel';
import { connectedText, readyNames } from './connect';
import { FolderMenu } from './FolderMenu';
import {
  failedToo,
  folderName,
  modelNames,
  modelOf,
  percentText,
  rangeSays,
  scoreText,
  share,
  shortDate,
} from './format';
import { noScoreText } from './history';
import {
  AgentsIcon,
  ChevronIcon,
  CompareIcon,
  EvalsIcon,
  FeedbackIcon,
  Mark,
  OverviewIcon,
  RunIcon,
} from './icons';
import { connectedAny } from './models';
import { at, band } from './published';
import { isShown, type RecentRun, type ShownRun } from './recent';
import { ThemeSwitch } from './ThemeSwitch';
import { api, formatCount } from './ui';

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
  /** Takes a folder off the list, and nothing more. */
  onForget: (repo: string) => void;
  /** Back to the first screen, with no folder open. */
  onClose: () => void;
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
  onConnected: () => Promise<void>;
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
              const onModel = r.result ? otherModelOf(r.result) : goingOn(r.run?.how);
              const partner = log ? props.partnerOf(log) : null;
              return (
                <li key={r.key} className={`recent-item${log && partner ? ' has-compare' : ''}`}>
                  <button
                    type="button"
                    className={`recent-run${current ? ' active' : ''}`}
                    title={recentTitle(r)}
                    aria-current={current ? 'page' : undefined}
                    onClick={() => {
                      onOpenRun(r.open);
                    }}
                  >
                    <span className="recent-name">{titleOf(r.evalId)}</span>
                    <RecentScore run={r} />
                    <span className="recent-agent">
                      {r.agent}
                      {onModel && ` on ${shortModel(onModel)}`}
                      {r.run && r.run.repo !== props.repo
                        ? ` in ${folderName(r.run.repo)}`
                        : `, ${shortDate(new Date(r.when).toISOString())}`}
                      {r.result && failedToo(r.result) && `, ${failedToo(r.result) ?? ''}`}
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
              {all ? 'Show fewer' : `Show ${formatCount(hidden)} more`}
            </button>
          )}
        </nav>
      )}

      <div className="sidebar-foot">
        <FolderMenu {...props} />
        {props.status && <Connected {...props} status={props.status} />}
        <button
          type="button"
          className="foot-button"
          title="Opens a new GitHub issue in your browser, with this app's version and your system"
          onClick={() => void api.sendFeedback()}
        >
          <FeedbackIcon />
          <span className="picker-label">Send feedback</span>
        </button>
      </div>
    </aside>
  );
}

/** Its agent and model, and what its small bar says, which have no room there. */
function recentTitle({ agent, result, run }: RecentRun): string {
  const model = result
    ? modelOf(result)
    : (run?.agentModel ?? modelNames(run?.progress.agentModels));
  const says = result?.likely && rangeSays(result.likely, result.graded, result.evalTasks);
  return [`${agent}, ${model ?? 'model not known'}`, says].filter(Boolean).join('\n');
}

function RecentScore({ run }: { run: RecentRun }) {
  if (run.state === 'running' && run.run) {
    const { done, tasks } = run.run.progress;
    return (
      <span className="recent-score live">
        {tasks === null ? 'starting' : `${formatCount(done)} of ${formatCount(tasks)}`}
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
      {run.result && percentText(run.result, false)}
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

/** What is ready to use, in a line, whatever kind it is. It opens the screen that connects a model. */
function Connected({
  status,
  checking,
  onCheck,
  onPoll,
  onConnected,
}: Props & {
  status: Outcome<Status>;
}) {
  const [open, setOpen] = useState(false);
  const on = status.ok && connectedAny(status.value);
  return (
    <>
      <button
        type="button"
        className="foot-button"
        aria-haspopup="dialog"
        title={on ? `Ready: ${readyNames(status.value).join(', ')}` : undefined}
        onClick={() => {
          setOpen(true);
        }}
      >
        <span className={`dot ${on ? 'dot-on' : 'dot-off'}`} aria-hidden="true" />
        <span className="picker-label" role="status">
          {checking ? 'Looking for models…' : connectedText(status)}
        </span>
        <ChevronIcon />
      </button>
      {open && (
        <ConnectDialog
          status={status}
          checking={checking}
          onCheck={onCheck}
          onPoll={onPoll}
          onChanged={onConnected}
          onClose={() => {
            setOpen(false);
          }}
        />
      )}
    </>
  );
}
