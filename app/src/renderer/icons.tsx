import type { ReactNode } from 'react';

// Small line icons, drawn on a 16-unit grid in the text's colour.

const Svg = ({ children }: { children: ReactNode }) => (
  <svg
    className="icon"
    viewBox="0 0 16 16"
    width="16"
    height="16"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.4"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    {children}
  </svg>
);

/** Three bars, as a scoreboard. */
export const OverviewIcon = () => (
  <Svg>
    <path d="M3 13.5V8.5M8 13.5V3.5M13 13.5V6.5" />
  </Svg>
);

/** A head and shoulders. */
export const AgentsIcon = () => (
  <Svg>
    <circle cx="8" cy="5.5" r="2.5" />
    <path d="M3 13.5c.6-2.6 2.6-4 5-4s4.4 1.4 5 4" />
  </Svg>
);

/** A checklist. */
export const EvalsIcon = () => (
  <Svg>
    <path d="M2.5 4.5l1.2 1.2L6 3.5M2.5 10.5l1.2 1.2L6 9.5M8.5 4.5h5M8.5 10.5h5" />
  </Svg>
);

/** A play triangle in a circle. */
export const RunIcon = () => (
  <Svg>
    <circle cx="8" cy="8" r="5.5" />
    <path d="M7 5.8v4.4L10.2 8z" />
  </Svg>
);

export const BackIcon = () => (
  <Svg>
    <path d="M13 8H3.5M7.5 4L3.5 8l4 4" />
  </Svg>
);

/** Two ranges, one over the other. */
export const CompareIcon = () => (
  <Svg>
    <path d="M2.5 5.5h11M2.5 10.5h11" />
    <rect x="4.5" y="4" width="5" height="3" rx="1.5" fill="currentColor" stroke="none" />
    <rect x="7" y="9" width="5" height="3" rx="1.5" />
  </Svg>
);

/** A small graph: nodes and edges. */
const GraphIcon = () => (
  <Svg>
    <circle cx="4" cy="4" r="1.8" />
    <circle cx="12" cy="8" r="1.8" />
    <circle cx="4" cy="12" r="1.8" />
    <path d="M5.6 4.9l4.8 2.2M5.6 11.1l4.8-2.2M4 5.8v4.4" />
  </Svg>
);

/** Angle brackets, as for code. */
const CodeIcon = () => (
  <Svg>
    <path d="M5.5 4.5L2 8l3.5 3.5M10.5 4.5L14 8l-3.5 3.5M9 3l-2 10" />
  </Svg>
);

/** How an agent is built: a graph for LangGraph, a prompt for Claude Code or a command, code for the rest. */
export function FrameworkIcon({ type }: { type: string }) {
  if (type === 'langgraph') return <GraphIcon />;
  if (type === 'claude-code' || type === 'command') return <TerminalIcon />;
  return <CodeIcon />;
}

export const FolderIcon = () => (
  <Svg>
    <path d="M2 4.5c0-.6.4-1 1-1h3l1.5 1.5H13c.6 0 1 .4 1 1v6c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z" />
  </Svg>
);

export const FeedbackIcon = () => (
  <Svg>
    <rect x="2" y="3.5" width="12" height="9" rx="1.5" />
    <path d="M2.5 4.5L8 8.8l5.5-4.3" />
  </Svg>
);

export const ChevronIcon = () => (
  <Svg>
    <path d="M4 6.5l4 4 4-4" />
  </Svg>
);

export const CloseIcon = () => (
  <Svg>
    <path d="M4 4l8 8M12 4l-8 8" />
  </Svg>
);

export const SearchIcon = () => (
  <Svg>
    <circle cx="7" cy="7" r="4.2" />
    <path d="M10.2 10.2l3.3 3.3" />
  </Svg>
);

export const ArrowIcon = () => (
  <Svg>
    <path d="M2.5 8h11M9 3.5L13.5 8 9 12.5" />
  </Svg>
);

export const OutIcon = () => (
  <Svg>
    <path d="M5.5 10.5l5-5M6 5.5h4.5V10" />
  </Svg>
);

export const CheckIcon = () => (
  <Svg>
    <path d="M3.5 8.5l3 3 6-7" />
  </Svg>
);

export const SunIcon = () => (
  <Svg>
    <circle cx="8" cy="8" r="2.8" />
    <path d="M8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M12.4 3.6l-1 1M4.6 11.4l-1 1" />
  </Svg>
);

export const MoonIcon = () => (
  <Svg>
    <path d="M13 9.6A5.5 5.5 0 0 1 6.4 3a5.5 5.5 0 1 0 6.6 6.6z" />
  </Svg>
);

export const ScreenIcon = () => (
  <Svg>
    <rect x="2" y="3" width="12" height="8" rx="1.5" />
    <path d="M6 13.5h4" />
  </Svg>
);

const QuestionIcon = () => (
  <Svg>
    <path d="M2.5 4.5c0-1 .7-1.5 1.5-1.5h8c.8 0 1.5.5 1.5 1.5v5c0 1-.7 1.5-1.5 1.5H7l-3 2.5V11c-.8 0-1.5-.5-1.5-1.5z" />
    <path d="M5.5 6h5M5.5 8.3h3" />
  </Svg>
);

const ToolsIcon = () => (
  <Svg>
    <path d="M10.5 2.5a3.3 3.3 0 0 0-3.2 4.2L2.8 11.2a1.4 1.4 0 0 0 2 2l4.5-4.5a3.3 3.3 0 0 0 4.1-4.2L11.5 6.4 9.6 4.5z" />
  </Svg>
);

const TerminalIcon = () => (
  <Svg>
    <rect x="2" y="3" width="12" height="10" rx="1.5" />
    <path d="M4.8 6.2L6.8 8l-2 1.8M8.5 10h2.7" />
  </Svg>
);

/** What an eval asks of an agent: to answer, to use tools, or to work in a container. */
export function KindIcon({ kind }: { kind: string }) {
  if (kind === 'tools') return <ToolsIcon />;
  if (kind === 'container') return <TerminalIcon />;
  return <QuestionIcon />;
}

/** The app's mark: where a score likely is, and the score, on the line from 0 to 100%. */
export const Mark = () => (
  <svg className="mark" viewBox="0 0 28 28" width="26" height="26" aria-hidden="true">
    <rect className="mark-band" x="6" y="9" width="18" height="10" rx="5" />
    <path className="mark-line" d="M2 14h24" />
    <path className="mark-tick" d="M16 5.5v17" />
  </svg>
);
