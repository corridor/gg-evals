import { type ReactNode, useState } from 'react';
import { type Outcome, UV_INSTALL_URL } from '../shared/api';
import { BackIcon } from './icons';
import { folderButton } from './transcript';

export const api = window.ggEval;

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
      {outcome.log !== undefined && <LogPlace path={outcome.log} />}
    </Message>
  );
}

/** Where a run's log is, or the folder of a run in containers. */
export function LogPlace({ path }: { path: string }) {
  return (
    <div className="log">
      <code className="path">{path}</code>
      <span className="log-actions">
        <CopyButton text={path} />
        <button type="button" className="pill" onClick={() => void api.showLog(path)}>
          {folderButton(navigator.userAgent)}
        </button>
      </span>
    </div>
  );
}

export function UvLink() {
  return (
    <p>
      <LinkButton href={UV_INSTALL_URL}>Install uv</LinkButton>
    </p>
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
