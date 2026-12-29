import { useEffect, useId, useRef, useState } from 'react';
import { MAX_MODEL_NAME } from '../shared/api';
import { CheckIcon, ChevronIcon } from './icons';
import { type ModelChoice, type ModelGroup, needsName } from './models';
import { Popover } from './Popover';

interface Props {
  /** What it is for, for screen readers: "grader". */
  name: string;
  groups: ModelGroup[];
  selected: string;
  onPick: (value: string) => void;
  /** What is wrong with a name typed in, or null. Without it, only the choices can be picked. */
  check?: (name: string) => string | null;
  /** Opens the screen that connects a model, for a choice that needs one. */
  onConnect: () => void;
}

/** A button that opens the models a part of a run can have, by who pays, with the reason on what can't be used now. */
export function ModelPicker({ name, groups, selected, onPick, check, onConnect }: Props) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  const pick = (value: string) => {
    onPick(value);
    setOpen(false);
    button.current?.focus();
  };
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      className="model-pick"
      trigger={({ ref, ...rest }) => (
        <button
          {...rest}
          ref={(el) => {
            button.current = el;
            if (typeof ref === 'object' && ref) ref.current = el;
          }}
          type="button"
          className="pill"
          aria-haspopup="dialog"
          aria-label={`Change the ${name}`}
        >
          Change
          <ChevronIcon />
        </button>
      )}
    >
      <ModelChoices
        {...{ name, groups, selected, check }}
        onPick={pick}
        onConnect={() => {
          setOpen(false);
          onConnect();
        }}
      />
    </Popover>
  );
}

/** What the picker opens. Exported for the tests. */
export function ModelChoices({ name, groups, selected, onPick, check, onConnect }: Props) {
  const list = useRef<HTMLDivElement>(null);
  const [typed, setTyped] = useState('');
  useEffect(() => {
    if (list.current) firstToFocus(list.current)?.focus();
  }, []);
  const choose = (value: string) => {
    if (!needsName(value)) {
      onPick(value);
      return;
    }
    // A provider alone: its model is the person's to name.
    setTyped(value);
    list.current?.querySelector('input')?.focus();
  };
  return (
    <div ref={list}>
      {groups.map((group) => (
        <Group key={group.title} {...{ group, selected, onConnect }} onPick={choose} />
      ))}
      {check && <Typed {...{ name, check, onPick }} text={typed} onText={setTyped} />}
    </div>
  );
}

/** Where the focus goes when the choices open: the one chosen, or else the first that can be. */
export const firstToFocus = (list: Pick<HTMLElement, 'querySelector'>): HTMLElement | null =>
  list.querySelector<HTMLElement>('[aria-pressed="true"]') ??
  list.querySelector<HTMLElement>('[aria-pressed][aria-disabled="false"]') ??
  list.querySelector<HTMLElement>('input');

function Group({
  group,
  selected,
  onPick,
  onConnect,
}: Pick<Props, 'selected' | 'onPick' | 'onConnect'> & { group: ModelGroup }) {
  const id = useId();
  return (
    <section className="model-group" aria-labelledby={id}>
      <h3 id={id}>{group.title}</h3>
      {group.choices.map((c) => (
        <Choice
          key={c.value}
          choice={c}
          selected={c.value === selected}
          onPick={onPick}
          onConnect={onConnect}
        />
      ))}
      {group.choices.length === 0 && <p className="model-none">{group.empty}</p>}
    </section>
  );
}

function Choice({
  choice: c,
  selected,
  onPick,
  onConnect,
}: {
  choice: ModelChoice;
  selected: boolean;
  onPick: (value: string) => void;
  onConnect: () => void;
}) {
  const fix = c.problem === null ? null : c.fix;
  const row = (
    <button
      type="button"
      className="model-choice"
      aria-pressed={selected}
      // Not `disabled`, which would keep the keyboard, and so its reader, from the reason.
      aria-disabled={c.problem !== null}
      onClick={() => {
        if (c.problem === null) onPick(c.value);
      }}
    >
      <span className="model-tick">{selected && <CheckIcon />}</span>
      <span className="model-choice-text">
        <span className="model-choice-name">
          {c.name}
          {c.recommended && <span className="model-tag">recommended</span>}
        </span>
        <span className="model-choice-about">
          {c.problem ?? c.about}
          {fix && 'instead' in fix && ` ${fix.instead}`}
        </span>
      </span>
    </button>
  );
  if (!fix || !('setUp' in fix)) return row;
  return (
    <div className="model-choice-row">
      {row}
      <button
        type="button"
        className="text-button"
        aria-label={`${fix.setUp}, to use ${c.name}`}
        onClick={onConnect}
      >
        {fix.setUp}
      </button>
    </div>
  );
}

function Typed({
  name,
  check,
  onPick,
  text,
  onText,
}: {
  name: string;
  check: (name: string) => string | null;
  onPick: (value: string) => void;
  text: string;
  onText: (text: string) => void;
}) {
  const id = useId();
  const typed = text.trim();
  const unfinished = typed === '' || needsName(typed);
  const problem = unfinished ? null : check(typed);
  const use = () => {
    if (!unfinished && problem === null) onPick(typed);
  };
  return (
    <div className="model-typed">
      <label htmlFor={id}>Another model</label>
      <div className="model-typed-row">
        <input
          id={id}
          type="text"
          value={text}
          placeholder="PROVIDER/MODEL"
          maxLength={MAX_MODEL_NAME}
          spellCheck={false}
          autoComplete="off"
          aria-label={`Another model for the ${name}, as PROVIDER/MODEL`}
          aria-describedby={`${id}-about`}
          aria-invalid={problem !== null}
          onChange={(e) => {
            onText(e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.metaKey || e.ctrlKey) return;
            e.preventDefault();
            use();
          }}
        />
        <button
          type="button"
          className="pill"
          disabled={unfinished || problem !== null}
          onClick={use}
        >
          Use
        </button>
      </div>
      <p id={`${id}-about`} className={problem ? 'field-problem' : 'model-none'} role="status">
        {problem ?? 'For a server on this computer that isn’t listed: openai-api/local-PORT/MODEL.'}
      </p>
    </div>
  );
}
