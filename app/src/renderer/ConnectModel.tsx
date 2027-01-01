import { type KeyboardEvent, type ReactNode, useEffect, useId, useRef, useState } from 'react';
import type { CliName, LocalServer, Outcome, Status } from '../shared/api';
import {
  type Checked,
  KEY_SERVICES,
  type Kept,
  keyService,
  type OtherServer,
  type Target,
} from '../shared/connect';
import { cliNames, setUp } from './cli-setup';
import {
  type Connection,
  cliToSetUp,
  connections,
  localFound,
  lockedServers,
  WAYS,
  type Way,
} from './connect';
import { CloseIcon } from './icons';
import { connectedAny } from './models';
import { CliSteps, usePolling } from './SetupGuide';
import { api, CopyButton, Failure, LinkButton, Message } from './ui';

export interface ConnectProps {
  status: Outcome<Status>;
  checking: boolean;
  onCheck: () => void;
  /** A quiet look at the status, for while the screen waits; it settles once the look is done. */
  onPoll: () => Promise<void>;
  /** Looks again after something was added or removed. */
  onChanged: () => Promise<void>;
  /** Puts the screen away, once there is something to go on with. */
  onHide?: () => void;
  /** The CLIs the chosen run needs in particular, where no other model will do. */
  need?: CliName[];
  /** What to call it, where something else is the page's heading. */
  heading?: 'h2' | 'h3';
}

const WAY_WORDS: Record<Way, { title: string; about: string }> = {
  cli: { title: 'Claude Code or Codex', about: 'On the subscription you already have' },
  key: { title: 'API key', about: 'OpenAI, Anthropic, Google and others' },
  local: { title: 'Local model', about: 'Ollama, LM Studio and others' },
  server: { title: 'Other server', about: "Anything that works like OpenAI's API" },
};

const SESSION_ONLY =
  'This computer has no safe place for keys, so gg-eval forgets it when you close the app. On Linux, a keyring such as GNOME Keyring or KWallet fixes that.';

/** What the form for a way is open on: a new one, or one to change. */
interface Open {
  way: Way;
  change: Target | null;
  /** What a new server's form starts with. */
  start?: LocalServer;
}

/**
 * Connecting models of any kind, and as many as the person likes: what is connected and where it came from, and the ways
 * to add another. While it waits for something outside the app, such as a sign-in, it looks again every few seconds.
 */
export function ConnectModel(props: ConnectProps) {
  const { status, checking, onCheck, onPoll, onHide, need = [], heading: Heading = 'h2' } = props;
  const missing = status.ok && need.length > 0 && !setUp(status.value.clis, need);
  const any = status.ok && connectedAny(status.value);
  const [open, setOpen] = useState<Open | null>(missing ? { way: 'cli', change: null } : null);
  // The one thing that will do is shown when a run comes to need it.
  useEffect(() => {
    if (missing) setOpen({ way: 'cli', change: null });
  }, [missing]);
  usePolling(!any || missing || open?.way === 'cli' || open?.way === 'local', onPoll);
  /** Counts what was added, changed or removed here, as the answer to a check is about what there was before. */
  const [changes, setChanges] = useState(0);
  const [said, setSaid] = useState<{ text: string; warn: boolean } | null>(null);
  /** The provider whose key was just saved, which is asked whether it accepts it. */
  const [fresh, setFresh] = useState<string | null>(null);
  const ways = useRef<HTMLFieldSetElement>(null);
  const id = useId();

  if (!status.ok) {
    return (
      <div className="guide">
        <Failure outcome={status} />
        <button type="button" className="pill" disabled={checking} onClick={onCheck}>
          {checking ? 'Checking…' : 'Check again'}
        </button>
      </div>
    );
  }

  const list = connections(status.value);
  const changed = async (text: string, kept: Kept = 'saved', provider: string | null = null) => {
    setFresh(null);
    // The form goes with the key that was in it, so the focus goes on to the way it was under.
    if (open) ways.current?.querySelector<HTMLElement>(`[data-way="${open.way}"]`)?.focus();
    setOpen(null);
    setChanges((n) => n + 1);
    setSaid({ text: kept === 'saved' ? text : `${text} ${SESSION_ONLY}`, warn: kept !== 'saved' });
    await props.onChanged();
    setFresh(provider);
  };
  const show = (next: Open) => {
    setSaid(null);
    setOpen(next);
  };
  const names = cliNames(need);

  return (
    <section className="guide connect" aria-labelledby={id}>
      <Heading id={id} className="guide-title">
        {missing ? `This run needs ${names}` : 'Connect a model'}
      </Heading>
      <p className="guide-why">
        {missing
          ? `The agent or grader you chose runs on ${names}. Set it up here, or change what the run uses.`
          : 'Some evals need a model to grade answers or play a customer. Connect as many as you like.'}
      </p>
      {list.length > 0 && (
        <ul className="connect-list" aria-label="Connected">
          {list.map((c) => (
            <Row
              key={`${c.id} ${String(changes)}`}
              connection={c}
              fresh={c.check?.kind === 'key' && c.check.id === fresh}
              onChange={(target) => {
                show({ way: target.kind === 'key' ? 'key' : 'server', change: target });
              }}
              onRemoved={() => changed(`${c.name} removed.`)}
            />
          ))}
        </ul>
      )}
      <div role="status" className="connect-said">
        {said && (said.warn ? <Message tone="warning">{said.text}</Message> : <p>{said.text}</p>)}
      </div>
      <fieldset className="connect-ways" ref={ways}>
        <legend className="visually-hidden">Ways to connect</legend>
        {WAYS.map((way) => {
          const on = open?.way === way;
          return (
            <button
              key={way}
              type="button"
              data-way={way}
              className="connect-way"
              aria-expanded={on}
              aria-controls={on ? `${id}-panel` : undefined}
              onClick={() => {
                if (on) setOpen(null);
                else show({ way, change: null });
              }}
            >
              <span className="connect-way-title">{WAY_WORDS[way].title}</span>
              <span className="connect-way-about">{WAY_WORDS[way].about}</span>
            </button>
          );
        })}
      </fieldset>
      {open && (
        <div className="connect-panel" id={`${id}-panel`}>
          {open.way === 'cli' && (
            <CliSteps
              clis={status.value.clis}
              need={need.length > 0 ? need : cliToSetUp(status.value)}
            />
          )}
          {open.way === 'key' && (
            <KeyForm
              key={open.change?.id}
              status={status.value}
              provider={open.change?.id ?? null}
              onSaved={changed}
            />
          )}
          {open.way === 'local' && (
            <LocalHelp
              status={status.value}
              onAdd={(start) => {
                ways.current?.querySelector<HTMLElement>('[data-way="server"]')?.focus();
                show({ way: 'server', change: null, start });
              }}
            />
          )}
          {open.way === 'server' && (
            <ServerForm
              key={open.change?.id ?? open.start?.address}
              start={open.start}
              server={status.value.added?.servers.find((s) => s.id === open.change?.id) ?? null}
              onSaved={changed}
            />
          )}
          {(open.way === 'cli' || open.way === 'local') && (
            <div className="guide-actions">
              <button type="button" className="pill" disabled={checking} onClick={onCheck}>
                {checking ? 'Looking…' : 'Look again'}
              </button>
              <span className="muted guide-poll">Looks again every few seconds.</span>
            </div>
          )}
        </div>
      )}
      {onHide && any && !missing && (
        <div className="guide-actions">
          <button type="button" className="pill" onClick={onHide}>
            Done
          </button>
        </div>
      )}
    </section>
  );
}

function Row({
  connection: c,
  fresh,
  onChange,
  onRemoved,
}: {
  connection: Connection;
  /** Whether its key was saved just now. */
  fresh: boolean;
  onChange: (target: Target) => void;
  onRemoved: () => Promise<void>;
}) {
  const [checked, setChecked] = useState<Outcome<Checked> | 'asking' | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const check = (target: Target) => {
    setChecked('asking');
    void api.checkConnection(target).then(setChecked);
  };
  const target = c.check;
  // biome-ignore lint/correctness/useExhaustiveDependencies: once for a key, however often this is drawn.
  useEffect(() => {
    if (fresh && target) check(target);
  }, [fresh]);
  const remove = (target: Target) => {
    void api.removeConnection(target).then((outcome) => {
      if (outcome.ok) void onRemoved();
      else setFailed(outcome.error);
    });
  };
  const answer =
    checked === null || checked === 'asking'
      ? null
      : checked.ok
        ? checked.value
        : { ok: false, said: checked.error };
  const { added } = c;
  return (
    <li className="connect-row">
      <span className={`dot ${c.problem === null ? 'dot-on' : 'dot-off'}`} aria-hidden="true" />
      <div className="connect-row-text">
        <p className="connect-name">{c.name}</p>
        <p className="connect-about">{c.about}</p>
        {c.problem && <p className="field-problem">{c.problem}</p>}
        {failed && (
          <p className="field-problem" role="alert">
            {failed}
          </p>
        )}
        <p role="status" className={answer?.ok === false ? 'field-problem' : 'connect-answer'}>
          {answer?.said}
        </p>
      </div>
      <div className="connect-row-actions">
        {target && (
          <button
            type="button"
            className="text-button"
            aria-label={`Check ${c.name}`}
            disabled={checked === 'asking'}
            onClick={() => {
              check(target);
            }}
          >
            {checked === 'asking' ? 'Checking…' : 'Check'}
          </button>
        )}
        {added && (
          <>
            <button
              type="button"
              className="text-button"
              aria-label={`${added.kind === 'key' ? 'Replace' : 'Change'} ${c.name}`}
              onClick={() => {
                onChange(added);
              }}
            >
              {added.kind === 'key' ? 'Replace' : 'Change'}
            </button>
            <button
              type="button"
              className="text-button"
              aria-label={`Remove ${c.name}`}
              onClick={() => {
                remove(added);
              }}
            >
              Remove
            </button>
          </>
        )}
      </div>
    </li>
  );
}

type Saved = (text: string, kept: Kept, provider?: string) => Promise<void>;

/** Saves with a button or Enter, and says what is wrong with what was typed, in the main process's words. */
export function useSaving<T>(
  save: () => Promise<Outcome<T>>,
  then: (kept: T) => Promise<void> | void,
) {
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const go = () => {
    if (saving) return;
    setSaving(true);
    setProblem(null);
    void save().then((outcome) => {
      setSaving(false);
      if (outcome.ok) void then(outcome.value);
      // Saying no to a question isn't a problem with the form.
      else if (outcome.reason !== 'cancelled') setProblem(outcome.error);
    });
  };
  // These fields can be inside the Run card's form, which Enter would start.
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== 'Enter' || e.metaKey || e.ctrlKey || !(e.target instanceof HTMLInputElement))
      return;
    if (e.target.type === 'radio') return;
    e.preventDefault();
    go();
  };
  return { saving, problem, go, onKeyDown };
}

export function SaveRow({
  saving,
  problem,
  onSave,
}: {
  saving: boolean;
  problem: string | null;
  onSave: () => void;
}) {
  return (
    <>
      {problem && (
        <p className="field-problem" role="alert">
          {problem}
        </p>
      )}
      <div className="guide-actions">
        <button type="button" className="pill pill-on" disabled={saving} onClick={onSave}>
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
    </>
  );
}

export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: ReactNode;
  children: (id: string, hint: string | undefined) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="connect-field">
      <label htmlFor={id}>{label}</label>
      {children(id, hint ? `${id}-hint` : undefined)}
      {hint && (
        <p className="connect-hint" id={`${id}-hint`}>
          {hint}
        </p>
      )}
    </div>
  );
}

export const PLAIN = { autoComplete: 'off', spellCheck: false } as const;

/** Said by both forms that take a key. */
const NOT_THE_AGENTS = "gg-eval never gives it to your agent's code.";

/** Exported for the tests. */
export function KeyForm({
  status,
  provider: first,
  onSaved,
}: {
  status: Status;
  /** The provider whose key is replaced, or null to add one. */
  provider: string | null;
  onSaved: Saved;
}) {
  const [provider, setProvider] = useState(first ?? 'openai');
  // Only the field ever holds the key: nothing here keeps it.
  const key = useRef<HTMLInputElement>(null);
  const model = useRef<HTMLInputElement>(null);
  const name = useId();
  const service = keyService(provider) ?? KEY_SERVICES[0];
  const { saving, problem, go, onKeyDown } = useSaving(
    () => api.saveKey(provider, key.current?.value ?? '', model.current?.value ?? null),
    (kept) => {
      if (key.current) key.current.value = '';
      return onSaved(`${service?.title ?? ''} API key added.`, kept, provider);
    },
  );
  if (!service) return null;
  const now = status.keys.find((k) => k.provider === provider);
  const theirs = now?.set && now.from !== 'app' ? now.from : (now?.insteadOf ?? null);
  const before = status.added?.keys.find((k) => k.provider === provider)?.model ?? null;
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: it only listens for Enter in its fields.
    <div onKeyDown={onKeyDown}>
      {first === null && (
        <fieldset className="connect-providers">
          <legend>Provider</legend>
          {KEY_SERVICES.map((s) => (
            <label key={s.provider}>
              <input
                type="radio"
                name={name}
                className="visually-hidden"
                checked={provider === s.provider}
                onChange={() => {
                  setProvider(s.provider);
                }}
              />
              {s.title}
            </label>
          ))}
        </fieldset>
      )}
      <Field
        label={`${first === null ? '' : 'New '}${service.title} API key`}
        hint={
          <>
            <LinkButton href={service.getKey}>Get a key from {service.title}</LinkButton>
            {theirs &&
              ` gg-eval will use this one instead of the one from ${theirs === 'dotenv' ? 'a .env file' : 'your shell'}.`}
          </>
        }
      >
        {(id, hint) => (
          <input
            {...PLAIN}
            key={provider}
            id={id}
            ref={key}
            type="password"
            placeholder="Paste it here"
            aria-describedby={hint}
          />
        )}
      </Field>
      {!service.suggests && (
        <Field
          label="Model"
          hint={`The name ${service.title} uses for it. You can type others when you run.`}
        >
          {(id, hint) => (
            <input
              {...PLAIN}
              key={provider}
              id={id}
              ref={model}
              type="text"
              defaultValue={before?.slice(provider.length + 1) ?? ''}
              aria-describedby={hint}
            />
          )}
        </Field>
      )}
      <p className="connect-note">
        {status.added?.saves === false
          ? 'This computer has no safe place for keys, so gg-eval forgets it when you close the app.'
          : 'Saved encrypted on this computer.'}{' '}
        {NOT_THE_AGENTS}
      </p>
      <SaveRow saving={saving} problem={problem} onSave={go} />
    </div>
  );
}

export function ServerForm({
  server,
  start,
  onSaved,
}: {
  server: OtherServer | null;
  start?: LocalServer;
  onSaved: Saved;
}) {
  const name = useRef<HTMLInputElement>(null);
  const address = useRef<HTMLInputElement>(null);
  const model = useRef<HTMLInputElement>(null);
  const key = useRef<HTMLInputElement>(null);
  const { saving, problem, go, onKeyDown } = useSaving(
    () =>
      api.saveServer({
        id: server?.id ?? null,
        name: name.current?.value ?? '',
        address: address.current?.value ?? '',
        model: model.current?.value ?? '',
        key: key.current?.value.trim() ?? '',
      }),
    (kept) => {
      const called = name.current?.value.trim() ?? '';
      if (key.current) key.current.value = '';
      return onSaved(`${called} ${server ? 'changed' : 'added'}.`, kept);
    },
  );
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: it only listens for Enter in its fields.
    <div onKeyDown={onKeyDown}>
      <div className="connect-pair">
        <Field label="Name">
          {(id) => (
            <input
              {...PLAIN}
              id={id}
              ref={name}
              type="text"
              placeholder="Work gateway"
              defaultValue={server?.name ?? start?.name}
            />
          )}
        </Field>
        <Field label="Model">
          {(id) => (
            <input
              {...PLAIN}
              id={id}
              ref={model}
              type="text"
              placeholder="llama-4-scout"
              defaultValue={server?.model.slice(`openai-api/${server.id}/`.length)}
            />
          )}
        </Field>
      </div>
      <Field
        label="Web address"
        hint="The part before /chat/completions, often ending in /v1. Use https, or http for a server on this computer."
      >
        {(id, hint) => (
          <input
            {...PLAIN}
            id={id}
            ref={address}
            type="text"
            inputMode="url"
            placeholder="https://models.example.com/v1"
            defaultValue={server?.address ?? (start && `http://${start.address}/v1`)}
            aria-describedby={hint}
          />
        )}
      </Field>
      <Field
        label="Key, if it needs one"
        hint={
          server?.hasKey ? 'Leave empty to keep your key. A new address needs it again.' : undefined
        }
      >
        {(id, hint) => (
          <input
            {...PLAIN}
            id={id}
            ref={key}
            type="password"
            placeholder="Paste it here"
            aria-describedby={hint}
          />
        )}
      </Field>
      <p className="connect-note">
        gg-eval contacts it only when you check it or run something on it. {NOT_THE_AGENTS}
      </p>
      <SaveRow saving={saving} problem={problem} onSave={go} />
    </div>
  );
}

const PROGRAMS = [
  {
    name: 'Ollama',
    href: 'https://ollama.com/download',
    how: 'Install it and get a model:',
    command: 'ollama pull gemma4',
  },
  {
    name: 'LM Studio',
    href: 'https://lmstudio.ai',
    how: 'Load a model, then start its server under Developer.',
    command: null,
  },
];

export function LocalHelp({
  status,
  onAdd,
}: {
  status: Status;
  onAdd: (server?: LocalServer) => void;
}) {
  const found = localFound(status);
  return (
    <>
      <div role="status">
        {found && <p className="connect-note">{found}</p>}
        {lockedServers(status).map((s) => (
          <p key={s.address} className="connect-note">
            {s.name} is running, but needs its API key.{' '}
            <button
              type="button"
              className="text-button"
              onClick={() => {
                onAdd(s);
              }}
            >
              Add its key
            </button>
          </p>
        ))}
      </div>
      <dl className="connect-programs">
        {PROGRAMS.map((p) => (
          <div key={p.name}>
            <dt>
              <LinkButton href={p.href}>{p.name}</LinkButton>
            </dt>
            <dd>
              {p.how}
              {p.command && (
                <span className="connect-command">
                  <code>{p.command}</code>
                  <CopyButton text={p.command} />
                </span>
              )}
            </dd>
          </div>
        ))}
      </dl>
      <p className="connect-note">
        Jan, vLLM, llama.cpp and similar programs show up too, on their usual ports. If yours
        doesn't,{' '}
        <button
          type="button"
          className="text-button"
          onClick={() => {
            onAdd();
          }}
        >
          add its address
        </button>
        .
      </p>
    </>
  );
}

/** The same screen on its own, over whatever is open, as the sidebar opens it. */
export function ConnectDialog({ onClose, ...props }: ConnectProps & { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="connect-dialog"
      aria-label="Connect a model"
      onClose={onClose}
      onCancel={onClose}
    >
      <button
        type="button"
        className="icon-button connect-close"
        aria-label="Close"
        onClick={() => dialog.current?.close()}
      >
        <CloseIcon />
      </button>
      <ConnectModel {...props} />
      {props.status.ok && <p className="engine-version">Engine {props.status.value.version}</p>}
    </dialog>
  );
}
