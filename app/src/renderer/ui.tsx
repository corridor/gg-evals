import { Fragment, type ReactNode, useState } from 'react';
import { type Outcome, UV_INSTALL_URL } from '../shared/api';
import { BackIcon } from './icons';

export const api = window.ggEval;

export const failed = (err: unknown): Outcome<never> => ({
  ok: false,
  reason: 'engine',
  error: String(err),
});

export const formatCount = (n: number): string => n.toLocaleString('en-US');

export function Message({
  tone = 'error',
  children,
}: {
  tone?: 'error' | 'warning' | 'info';
  children: ReactNode;
}) {
  return (
    <div className={`message message-${tone}`} role={tone === 'error' ? 'alert' : 'status'}>
      {children}
    </div>
  );
}

/** Shows a failure from the engine as it wrote it. */
export function Failure({ outcome }: { outcome: Extract<Outcome<unknown>, { ok: false }> }) {
  return (
    <Message tone={outcome.reason === 'cancelled' ? 'info' : 'error'}>
      <pre className="plain">{outcome.error}</pre>
      {outcome.reason === 'uv-missing' && <UvLink />}
    </Message>
  );
}

export function UvLink() {
  return (
    <p>
      <LinkButton href={UV_INSTALL_URL}>Install uv</LinkButton>
    </p>
  );
}

/**
 * Text whose names break well: one with hyphens, such as a model's, goes to the next line whole when it fits there, one
 * too long for a line breaks after its slashes first, and one with underscores breaks after them.
 */
export function Whole({ children }: { children: string }) {
  return children.split(/( )/).map((word, i) =>
    /[-_]/.test(word) ? (
      // biome-ignore lint/suspicious/noArrayIndexKey: the words of one text, in order.
      <span key={i} className={word.includes('-') ? 'whole' : undefined}>
        {word.split(/(?<=[_/])/).map((part, j, parts) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: the parts of one name, in order.
          <Fragment key={j}>
            {parts.length > 1 && part.includes('-') ? <span className="whole">{part}</span> : part}
            <wbr />
          </Fragment>
        ))}
      </span>
    ) : (
      word
    ),
  );
}

export function LinkButton({ href, children }: { href: string; children: ReactNode }) {
  return (
    <button type="button" className="link" onClick={() => void api.openLink(href)} title={href}>
      {children}
    </button>
  );
}

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="pill"
      onClick={() => {
        void api.copyText(text).then(() => {
          setCopied(true);
          setTimeout(() => {
            setCopied(false);
          }, 1500);
        });
      }}
    >
      {copied ? 'Copied' : label}
    </button>
  );
}

export function Loading({ children }: { children: ReactNode }) {
  return (
    <div className="loading" role="status">
      <p className="muted">{children}</p>
      <div className="indeterminate" aria-hidden="true" />
    </div>
  );
}

export function BackButton({ label, onBack }: { label: string; onBack: () => void }) {
  return (
    <button type="button" className="pill quiet back" onClick={onBack}>
      <BackIcon />
      {label}
    </button>
  );
}
