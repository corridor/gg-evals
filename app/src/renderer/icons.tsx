import type { ReactNode } from 'react';

// Small line icons for the sidebar, drawn on a 16-unit grid in the text's colour.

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

export const FolderIcon = () => (
  <Svg>
    <path d="M2 4.5c0-.6.4-1 1-1h3l1.5 1.5H13c.6 0 1 .4 1 1v6c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z" />
  </Svg>
);
