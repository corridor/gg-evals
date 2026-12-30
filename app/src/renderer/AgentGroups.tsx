import { Fragment, type ReactNode } from 'react';
import type { FoundAgent } from '../shared/api';
import { type AgentGroup, claudeCodeNote, isOpen, whatIs } from './agent-groups';
import { ChevronIcon } from './icons';
import { Whole } from './ui';

/** Each group of agents under its name. What the person likely doesn't mean is there too, closed. */
export function AgentGroups({
  groups,
  toggled,
  onToggle,
  children,
}: {
  groups: AgentGroup[];
  toggled: Record<string, boolean>;
  onToggle: (key: string, open: boolean) => void;
  children: (agents: FoundAgent[]) => ReactNode;
}) {
  return groups.map((g) =>
    // One that starts closed can be opened, and one that starts open has nothing to close it for.
    g.closed ? (
      <details
        key={g.key}
        className="agent-folder"
        open={isOpen(g, toggled)}
        onToggle={(e) => {
          onToggle(g.key, e.currentTarget.open);
        }}
      >
        <summary>
          <ChevronIcon />
          <span className="agent-folder-name">{g.title}</span>
          <span className="agent-folder-count">{g.agents.length}</span>
          {g.note && <span className="agent-folder-note">{g.note}</span>}
        </summary>
        {children(g.agents)}
      </details>
    ) : (
      <section key={g.key} className="agent-folder">
        {g.title && <h3 className="agent-folder-name">{g.title}</h3>}
        {g.title && g.note && <p className="agent-folder-note">{g.note}</p>}
        {children(g.agents)}
      </section>
    ),
  );
}

/** What an agent is, and under it where, and why it may not be the one that the person means. */
export function AgentWhere({
  agent,
  saved,
  named = false,
}: {
  agent: FoundAgent;
  saved: boolean;
  /** Whether its framework is said beside this already. */
  named?: boolean;
}) {
  const note = claudeCodeNote(agent);
  return (
    <>
      {(agent.about || !(note || named)) && (
        <span className="agent-what">
          <Whole>{whatIs(agent, saved)}</Whole>
        </span>
      )}
      {note ? (
        <span className="agent-note">{note}</span>
      ) : (
        <>
          {agent.file && (
            <code className="agent-file" title={agent.file}>
              {agent.file.split('/').map((part, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: the parts of a path never change order, and can repeat.
                <Fragment key={i}>
                  {i > 0 && (
                    <>
                      /<wbr />
                    </>
                  )}
                  {part}
                </Fragment>
              ))}
            </code>
          )}
          {!saved && agent.why && <span className="agent-unsure">{agent.why}</span>}
        </>
      )}
    </>
  );
}
