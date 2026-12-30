import { Fragment, useContext, useId, useRef, useState } from 'react';
import type { OtherAgent } from '../shared/api';
import { Field, PLAIN, SaveRow, useSaving } from './ConnectModel';
import { folderName } from './format';
import { ChevronIcon } from './icons';
import { AddHelpContext } from './proposal';
import { api } from './ui';

const KINDS = { command: 'Command', http: 'Web address' } as const;
const ASKED = { chat: "Like OpenAI's chat API", own: 'With my own JSON' } as const;

interface Props {
  repo: string;
  /** Hears its name, once it is saved. */
  onSaved?: ((name: string) => void) | undefined;
}

/** Adding an agent in any language, by the command that starts it or the web address where it answers. */
export function OtherAgentForm({ repo, onSaved }: Props) {
  return (
    <details
      className="disclosure"
      onToggle={(e) => {
        if (e.currentTarget.open) toForm(e.currentTarget);
      }}
    >
      <summary className="pill">
        Use a command or web address
        <ChevronIcon />
      </summary>
      <div className="add-by-hand">
        <p>
          For an agent in any language. gg-eval asks it each question and grades its answer. It
          can&apos;t run the evals that hand an agent their own tools.
        </p>
        <Fields repo={repo} onSaved={onSaved} />
      </div>
    </details>
  );
}

/** Brings the form that was just opened into view, with the cursor in its first field. */
function toForm(details: HTMLElement) {
  details.querySelector<HTMLInputElement>('input[type="text"]')?.focus({ preventScroll: true });
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  details
    .querySelector('.add-by-hand')
    ?.scrollIntoView({ block: 'nearest', behavior: still ? 'auto' : 'smooth' });
}

function Fields({ repo, onSaved }: Props) {
  const { onAdded } = useContext(AddHelpContext);
  const [kind, setKind] = useState<keyof typeof KINDS>('command');
  const [asked, setAsked] = useState<keyof typeof ASKED>('chat');
  const form = useRef<HTMLDivElement>(null);
  const typed = (name: string) =>
    form.current?.querySelector<HTMLInputElement>(`[name="${name}"]`)?.value ?? '';
  const { saving, problem, go, onKeyDown } = useSaving(
    async () => {
      const shared = { name: typed('name').trim(), answer: typed('answer') };
      const agent: OtherAgent =
        kind === 'command'
          ? { type: kind, ...shared, command: typed('command'), folder: typed('folder') }
          : {
              ...{ type: kind, ...shared, address: typed('address'), model: typed('model') },
              ...{
                body: asked === 'own' ? typed('body') : null,
                variable: typed('variable').trim(),
              },
            };
      const outcome = await api.addOther(repo, agent);
      return outcome.ok ? { ok: true as const, value: agent.name } : outcome;
    },
    (name) => {
      onSaved?.(name);
      onAdded(repo, name);
    },
  );
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: it only listens for Enter in its fields.
    <div ref={form} onKeyDown={onKeyDown}>
      <Choice legend="How gg-eval reaches it" of={KINDS} chosen={kind} onChoose={setKind} />
      {fieldsFor(kind, repo, asked, setAsked)}
      <SaveRow saving={saving} problem={problem} onSave={go} />
    </div>
  );
}

/** The fields of one kind. Keyed by it, or what is typed in one's first field would stay in the other's. */
export const fieldsFor = (
  kind: keyof typeof KINDS,
  repo: string,
  asked: keyof typeof ASKED,
  setAsked: (asked: keyof typeof ASKED) => void,
) =>
  kind === 'command' ? (
    <Fragment key="command">
      <Field
        label="Command"
        hint="Started once for each question, without a shell. It gets the question on standard input, or in the place of {question}, and what it prints is the answer."
      >
        {(id, hint) => (
          <input
            {...PLAIN}
            id={id}
            name="command"
            type="text"
            placeholder="node bot.js"
            aria-describedby={hint}
          />
        )}
      </Field>
      <div className="connect-pair">
        <Name />
        <Field label="Folder it runs in">
          {(id) => (
            <input
              {...PLAIN}
              id={id}
              name="folder"
              type="text"
              placeholder={`The top of ${folderName(repo)}`}
            />
          )}
        </Field>
      </div>
      <AnswerField label="Where the answer is, if it prints JSON" />
    </Fragment>
  ) : (
    <Fragment key="http">
      <Field
        label="Web address"
        hint={
          asked === 'chat'
            ? 'Up to what comes before /chat/completions, which is often /v1. It starts with https, or with http on this computer.'
            : 'It starts with https, or with http on this computer.'
        }
      >
        {(id, hint) => (
          <input
            {...PLAIN}
            id={id}
            name="address"
            type="text"
            inputMode="url"
            placeholder="http://127.0.0.1:8000/v1"
            aria-describedby={hint}
          />
        )}
      </Field>
      <Choice legend="How it is asked" of={ASKED} chosen={asked} onChoose={setAsked} />
      {asked === 'own' && (
        <>
          <Field label="JSON to send" hint="With {question} where the question goes.">
            {(id, hint) => (
              <textarea
                {...PLAIN}
                id={id}
                name="body"
                rows={3}
                defaultValue={'{"question": "{question}"}'}
                aria-describedby={hint}
              />
            )}
          </Field>
          <AnswerField label="Where the answer is in its reply" />
        </>
      )}
      <div className="connect-pair">
        <Name />
        {asked === 'chat' && (
          <Field label="Model, if it needs one">
            {(id) => <input {...PLAIN} id={id} name="model" type="text" />}
          </Field>
        )}
      </div>
      <Field
        label="Environment variable with its key, if it needs one"
        hint="Its name, not the key. gg-eval sends the key as a bearer token, and never shows or saves it."
      >
        {(id, hint) => (
          <input
            {...PLAIN}
            id={id}
            name="variable"
            type="text"
            placeholder="MY_API_KEY"
            aria-describedby={hint}
          />
        )}
      </Field>
    </Fragment>
  );

const Name = () => (
  <Field label="Name">
    {(id) => <input {...PLAIN} id={id} name="name" type="text" placeholder="support" />}
  </Field>
);

const AnswerField = ({ label }: { label: string }) => (
  <Field label={label}>
    {(id) => <input {...PLAIN} id={id} name="answer" type="text" placeholder="output.text" />}
  </Field>
);

function Choice<K extends string>({
  legend,
  of,
  chosen,
  onChoose,
}: {
  legend: string;
  of: Record<K, string>;
  chosen: K;
  onChoose: (key: K) => void;
}) {
  const name = useId();
  return (
    <fieldset className="connect-providers">
      <legend>{legend}</legend>
      {(Object.keys(of) as K[]).map((key) => (
        <label key={key}>
          <input
            type="radio"
            name={name}
            className="visually-hidden"
            checked={chosen === key}
            onChange={() => {
              onChoose(key);
            }}
          />
          {of[key]}
        </label>
      ))}
    </fieldset>
  );
}
