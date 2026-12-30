import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import type { CatalogEntry, Outcome, Status, SuggestResult } from '../shared/api';
import { type EvalRow, evalRows, firstSentence } from './evals';
import { CloseIcon, KindIcon, SearchIcon } from './icons';
import type { Reader } from './models';
import { NeedLine } from './NeedLine';
import { moveActive } from './popover-list';
import { bestFirst } from './published';
import { RangeBar } from './RangeBar';
import { Failure, formatCount } from './ui';

/** The search box's id, for the blank in the question to send the focus to. */
export const EVAL_SEARCH = 'eval-search';

interface Props {
  /** Null while the catalog is being read. */
  entries: CatalogEntry[] | null;
  agent: string | null;
  suggestions: Outcome<SuggestResult> | null;
  asking: boolean;
  /** What is connected, or null while that isn't known. */
  status: Status | null;
  /** Who reads the agent to suggest evals, or null while nothing that can is connected. */
  reader: Reader | null;
  onSuggest: (again: boolean) => void;
  onPick: (evalId: string) => void;
}

/** Finds the eval to run: a search over the ones that can run, or the ones suggested for the agent. */
export function EvalSearch(props: Props) {
  const { entries, agent, suggestions, asking, reader, onSuggest, onPick } = props;
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  // Suggestions show until the person searches or asks for every eval.
  const [everyFor, setEveryFor] = useState<SuggestResult | null>(null);
  const search = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    search.current?.focus();
  }, []);
  useEffect(() => {
    list.current
      ?.querySelector(`[data-row="${String(active)}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const suggested = suggestions?.ok ? suggestions.value : null;
  const fits = suggested !== everyFor ? suggested : null;
  const { suggesting, thinking, rows } = evalRows(entries, query, fits, asking);
  const pick = (row: EvalRow | undefined) => {
    if (row && row.cantRun === null) onPick(row.id);
  };

  const suggest = (again: boolean) => {
    setQuery('');
    setEveryFor(null);
    setActive(0);
    onSuggest(again);
  };

  let body: ReactNode;
  if (thinking) body = <Thinking agent={agent ?? ''} reader={reader?.name ?? null} />;
  else if (entries === null) body = <Skeleton rows={4} />;
  else {
    body = (
      <>
        <div
          ref={list}
          id={id}
          role="listbox"
          aria-label={suggesting ? 'Suggested evals' : 'Evals'}
        >
          {rows.map((row, i) => (
            // biome-ignore lint/a11y/useKeyWithClickEvents: the keys go to the search box, which names the active row.
            <div
              key={row.id}
              id={`${id}-${String(i)}`}
              data-row={i}
              role="option"
              tabIndex={-1}
              aria-selected={i === active}
              aria-disabled={row.cantRun !== null}
              className={`eval-row${i === active ? ' active' : ''}`}
              onPointerMove={() => {
                setActive(i);
              }}
              onMouseDown={(e) => {
                e.preventDefault();
              }}
              onClick={() => {
                pick(row);
              }}
            >
              <span className="eval-row-lead">
                {suggesting ? i + 1 : <KindIcon kind={row.entry?.kind ?? ''} />}
              </span>
              <span className="eval-row-text">
                <span className="eval-row-title">{row.title}</span>
                <span className="eval-row-about">{row.text}</span>
                {row.entry && <NeedLine entry={row.entry} status={props.status} />}
                {row.cantRun && (
                  <span className="eval-row-cant">Can&apos;t run: {row.cantRun}</span>
                )}
              </span>
              <span className="eval-row-side">
                {row.entry && <span>{formatCount(row.entry.tasks)} tasks</span>}
                {row.entry && row.entry.published.length > 0 && (
                  <RangeBar published={bestFirst(row.entry.published)} still />
                )}
              </span>
            </div>
          ))}
        </div>
        {rows.length === 0 && (
          <p className="eval-none">
            {suggesting
              ? `No eval in the catalog fits ${agent ?? 'this agent'}.`
              : 'No eval that can run matches. The Evals screen has all of them.'}
          </p>
        )}
        {suggesting && fits && (
          <Why
            result={fits}
            reader={reader}
            onAgain={() => {
              suggest(true);
            }}
          />
        )}
      </>
    );
  }

  return (
    <>
      <div className="eval-search">
        <SearchIcon />
        <input
          ref={search}
          id={EVAL_SEARCH}
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls={id}
          aria-activedescendant={rows[active] ? `${id}-${String(active)}` : undefined}
          aria-label="Search evals"
          placeholder={
            agent
              ? `Search evals, or have some suggested for ${agent}`
              : 'Search evals by name or by what they test'
          }
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          onKeyDown={(e) => {
            const to = moveActive(e.key, active, rows.length);
            if (to !== null) {
              e.preventDefault();
              setActive(to);
            } else if (
              e.key === 'Enter' &&
              !e.metaKey &&
              !e.ctrlKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              pick(rows[active]);
            } else if (e.key === 'Escape' && query !== '') {
              setQuery('');
              setActive(0);
            }
          }}
        />
        {query !== '' && (
          <button
            type="button"
            className="icon-button"
            aria-label="Clear the search"
            onClick={() => {
              setQuery('');
              setActive(0);
              search.current?.focus();
            }}
          >
            <CloseIcon />
          </button>
        )}
      </div>

      <div className="suggest-strip">
        {agent === null ? (
          <span>
            Once you choose an agent, {reader?.name ?? 'a model you connect'} can suggest evals that
            fit it.
          </span>
        ) : suggested === null || asking ? (
          <>
            <button
              type="button"
              className="pill pill-mark"
              disabled={asking || reader === null}
              onClick={() => {
                suggest(false);
              }}
            >
              {asking ? 'Suggesting…' : 'Suggest evals'}
            </button>
            <span>
              {reader ? (
                <>
                  <strong>{reader.uses}</strong> Sends up to 8 of this agent&apos;s files, such as
                  its code and README, to {reader.name}
                  {reader.on && `, on ${reader.on}`}.
                </>
              ) : (
                'A model you connect can suggest evals that fit this agent.'
              )}
            </span>
          </>
        ) : (
          <>
            <span className="suggest-title">
              {suggesting ? `Suggested for ${agent}` : 'Every eval you can run'}
            </span>
            <button
              type="button"
              className="pill"
              onClick={() => {
                setQuery('');
                setEveryFor(suggesting ? suggested : null);
                setActive(0);
              }}
            >
              {suggesting ? 'Show every eval' : 'Show the suggested'}
            </button>
          </>
        )}
      </div>
      <p className="visually-hidden" role="status">
        {asking && `Finding evals that fit ${agent ?? ''}`}
        {!asking &&
          suggested &&
          `${formatCount(suggested.suggestions.length)} ${suggested.suggestions.length === 1 ? 'eval' : 'evals'} suggested`}
      </p>

      <div className="eval-rows">
        {!asking && suggestions && !suggestions.ok && <Failure outcome={suggestions} />}
        {body}
      </div>
    </>
  );
}

/** What the model made of the agent and what it read, its reasons in full, and a way to ask again. */
function Why({
  result,
  reader,
  onAgain,
}: {
  result: SuggestResult;
  reader: Reader | null;
  onAgain: () => void;
}) {
  const longer = result.suggestions.filter((s) => firstSentence(s.reason) !== s.reason.trim());
  return (
    <details
      className="profile"
      onToggle={(e) => {
        if (e.currentTarget.open) e.currentTarget.scrollIntoView({ block: 'nearest' });
      }}
    >
      <summary>Why these, and what it read</summary>
      <p>{result.profile}</p>
      {longer.length > 0 && (
        <dl>
          {longer.map((s) => (
            <div key={s.evalId}>
              <dt>{s.title}</dt>
              <dd>{s.reason}</dd>
            </div>
          ))}
        </dl>
      )}
      <p>
        {result.read.length === 0 ? (
          <>Written by {result.model} from the agent&apos;s description (about) in gg-eval.yaml.</>
        ) : (
          <>
            Written by {result.model}, which read{' '}
            {result.read.map((f, i) => (
              <span key={f}>
                {i > 0 && ', '}
                <code className="path">{f}</code>
              </span>
            ))}
            .
          </>
        )}
      </p>
      <p className="profile-again">
        <button type="button" className="pill" disabled={reader === null} onClick={onAgain}>
          Suggest again
        </button>
        {reader && <span>{reader.uses}</span>}
      </p>
    </details>
  );
}

function Thinking({ agent, reader }: { agent: string; reader: string | null }) {
  const who = reader ?? 'the model';
  return (
    <>
      <p className="thinking" aria-hidden="true">
        <span className="thinking-text">
          {who.charAt(0).toUpperCase() + who.slice(1)} is reading {agent}
        </span>
      </p>
      <Skeleton rows={3} />
    </>
  );
}

/** Rows the size of the ones to come, so nothing moves when they do. */
function Skeleton({ rows }: { rows: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: they are all the same.
        <div key={i} className="eval-row">
          <span className="bone bone-lead" />
          <span className="eval-row-text">
            <span className="bone bone-title" />
            <span className="bone bone-text" />
          </span>
        </div>
      ))}
    </div>
  );
}
