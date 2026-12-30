import { useEffect, useRef, useState } from 'react';
import type { CatalogEntry, Outcome, RunResult, Status } from '../shared/api';
import { otherModelOf } from '../shared/other-model';
import { Differs } from './Differs';
import { type EvalFilter, type EvalSort, kindCounts, kindName, listEvals, openEval } from './evals';
import { share } from './format';
import { ArrowIcon, CheckIcon, CloseIcon, KindIcon, OutIcon, SearchIcon } from './icons';
import { NeedLine } from './NeedLine';
import { canRunNow } from './needs';
import { Picker } from './Picker';
import { bestFirst, publishedCount, publishedText } from './published';
import { RangeBar } from './RangeBar';
import { PublishedResults, YourRun } from './Scores';
import { api, Failure, formatCount, Loading } from './ui';

interface Props {
  catalog: Outcome<CatalogEntry[]> | null;
  onReload: () => void;
  onRun: (evalId: string) => void;
  /** The repository's runs, newest first. */
  results: RunResult[];
  agent: string | null;
  /** What is connected, or null while that isn't known. */
  status: Status | null;
}

const SORTS: { value: EvalSort; label: string; hint: string }[] = [
  { value: 'catalog', label: 'Catalog order', hint: 'as gg-eval lists them' },
  { value: 'name', label: 'Name', hint: 'A to Z' },
  { value: 'short', label: 'Shortest', hint: 'fewest tasks first' },
  { value: 'published', label: 'Most published', hint: 'most published scores first' },
];

export function EvalsView({ catalog, onReload, onRun, results, agent, status }: Props) {
  const [filter, setFilter] = useState<EvalFilter>({
    query: '',
    kind: null,
    runnable: false,
    sort: 'catalog',
  });
  const change = (next: Partial<EvalFilter>) => {
    setFilter((f) => ({ ...f, ...next }));
  };
  const [openId, setOpenId] = useState<string | null>(null);
  const openedFrom = useRef<HTMLElement | null>(null);

  const entries = catalog?.ok ? catalog.value : [];
  const canRun = (e: CatalogEntry) => canRunNow(e, status);
  const shown = listEvals(entries, filter, canRun);
  const open = openEval(entries, filter, openId, canRun);
  const runnable = entries.filter(canRun).length;
  const search = useRef<HTMLInputElement>(null);
  const close = () => {
    setOpenId(null);
    // The card it was opened from may be filtered away since.
    const from = openedFrom.current;
    if (from?.isConnected) from.focus();
    else search.current?.focus();
  };

  return (
    <section className={`view evals-view${open ? ' with-detail' : ''}`}>
      <header className="evals-head">
        <h1 className="title">Evals</h1>
        {/* It keeps its line while the catalog is read. */}
        <p>
          {entries.length > 0
            ? `${formatCount(entries.length)} public evals, ${formatCount(runnable)} you can run now`
            : ' '}
        </p>
      </header>

      <div className="evals-bar">
        <label className="search-field">
          <SearchIcon />
          <input
            ref={search}
            type="search"
            placeholder="Search evals"
            aria-label="Search evals"
            value={filter.query}
            onChange={(e) => {
              change({ query: e.target.value });
            }}
          />
        </label>
        <fieldset className="segmented kinds">
          <legend className="visually-hidden">Kind</legend>
          {[
            {
              kind: null,
              label: 'All',
              count: listEvals(entries, { ...filter, kind: null }, canRun).length,
            },
            ...kindCounts(entries, filter, canRun).map((k) => ({ ...k, label: kindName(k.kind) })),
          ].map((k) => (
            <label key={k.label}>
              <input
                type="radio"
                name="kind"
                className="visually-hidden"
                checked={filter.kind === k.kind}
                onChange={() => {
                  change({ kind: k.kind });
                }}
              />
              {k.label} <span className="segment-count">{k.count}</span>
            </label>
          ))}
        </fieldset>
        <div className="evals-filters">
          <button
            type="button"
            className={`pill${filter.runnable ? ' pill-on' : ''}`}
            aria-pressed={filter.runnable}
            onClick={() => {
              change({ runnable: !filter.runnable });
            }}
          >
            {filter.runnable && <CheckIcon />}
            Can run now
          </button>
          <Picker
            name="Sort"
            label={SORTS.find((s) => s.value === filter.sort)?.label}
            items={SORTS}
            selected={filter.sort}
            onPick={(value) => {
              change({ sort: value as EvalSort });
            }}
          />
        </div>
      </div>

      {catalog === null && <Loading>Reading the catalog…</Loading>}
      {catalog && !catalog.ok && (
        <>
          <Failure outcome={catalog} />
          <button type="button" className="go" onClick={onReload}>
            Try again
          </button>
        </>
      )}
      {catalog?.ok && shown.length === 0 && (
        <p className="evals-none">
          No evals match.{' '}
          <button
            type="button"
            className="text-button"
            onClick={() => {
              change({ query: '', kind: null, runnable: false });
            }}
          >
            Clear the filters
          </button>
        </p>
      )}

      <div className="evals-body">
        <ul className="eval-cards">
          {shown.map((e) => (
            <EvalCard
              key={e.id}
              entry={e}
              status={status}
              open={e.id === openId}
              onOpen={(from) => {
                openedFrom.current = from;
                setOpenId(e.id === openId ? null : e.id);
              }}
              onRun={onRun}
            />
          ))}
        </ul>
        {open && (
          <EvalDetail
            key={open.id}
            entry={open}
            status={status}
            runs={results.filter(
              (r) =>
                r.evalId === open.id &&
                otherModelOf(r) === null &&
                (agent === null || r.agent === agent),
            )}
            onRun={onRun}
            onClose={close}
          />
        )}
      </div>
    </section>
  );
}

function EvalCard({
  entry: e,
  status,
  open,
  onOpen,
  onRun,
}: {
  entry: CatalogEntry;
  status: Status | null;
  open: boolean;
  onOpen: (from: HTMLElement) => void;
  onRun: (evalId: string) => void;
}) {
  const best = bestFirst(e.published);
  return (
    <li className={`eval-card${open ? ' open' : ''}${e.cantRun ? ' cant' : ''}`}>
      <div className="eval-card-kind">
        <KindIcon kind={e.kind} />
        {kindName(e.kind)}
        {e.needs.map((n) => (
          <span key={n} className="chip">
            needs {n}
          </span>
        ))}
      </div>
      <h2>
        {/* The whole card opens it: the button's ::after covers the card, under the Run button. */}
        <button
          type="button"
          className="eval-card-open"
          aria-expanded={open}
          onClick={(ev) => {
            onOpen(ev.currentTarget);
          }}
        >
          {e.title}
        </button>
      </h2>
      <p className="eval-card-about">{e.description}</p>
      <NeedLine entry={e} status={status} />
      <div className="eval-card-published">
        {best[0] ? (
          <>
            <RangeBar published={best} still />
            <p>
              {publishedCount(e)}, up to {publishedText(best[0])}
            </p>
          </>
        ) : (
          <p>No published scores</p>
        )}
      </div>
      <div className="eval-card-foot">
        <span>{formatCount(e.tasks)} tasks</span>
        {e.cantRun ? (
          <span className="eval-card-cant">{e.cantRun}</span>
        ) : (
          <button
            type="button"
            className="run-it"
            aria-label={`Run ${e.title}`}
            onClick={() => {
              onRun(e.id);
            }}
          >
            Run it
            <ArrowIcon />
          </button>
        )}
      </div>
    </li>
  );
}

/** Exported for the tests. */
export function EvalDetail({
  entry: e,
  status = null,
  runs,
  onRun,
  onClose,
}: {
  entry: CatalogEntry;
  status?: Status | null;
  /** The person's own on this eval, newest first. */
  runs: RunResult[];
  onRun: (evalId: string) => void;
  onClose: () => void;
}) {
  const result = runs.find((r) => share(r) !== null) ?? null;
  const heading = useRef<HTMLHeadingElement>(null);
  const latest = useRef(onClose);
  latest.current = onClose;
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') latest.current();
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, []);

  return (
    <aside className="sheet eval-detail" aria-label={e.title}>
      <div className="eval-detail-top">
        <span className="eval-card-kind">
          <KindIcon kind={e.kind} />
          {kindName(e.kind)}
        </span>
        <button type="button" className="icon-button" aria-label="Close" onClick={onClose}>
          <CloseIcon />
        </button>
      </div>
      <h2 ref={heading} tabIndex={-1}>
        {e.title}
      </h2>
      <p className="eval-detail-about">{e.description}</p>
      <NeedLine entry={e} status={status} />
      <div className="eval-detail-actions">
        {e.cantRun ? (
          <p className="eval-detail-cant">Can&apos;t run: {e.cantRun}</p>
        ) : (
          <button
            type="button"
            className="go"
            onClick={() => {
              onRun(e.id);
            }}
          >
            Run it
            <ArrowIcon />
          </button>
        )}
        {e.source.startsWith('https://') && (
          <button
            type="button"
            className="pill"
            title={e.source}
            onClick={() => void api.openLink(e.source)}
          >
            Source
            <OutIcon />
          </button>
        )}
      </div>
      <dl className="facts">
        <dt>Tasks</dt>
        <dd>{formatCount(e.tasks)}</dd>
        {e.needs.length > 0 && (
          <>
            <dt>Needs</dt>
            <dd>{e.needs.join(', ')}</dd>
          </>
        )}
        <dt>License</dt>
        <dd>{e.licenses.join(', ') || 'none recorded'}</dd>
        {e.publishedGrader && (
          <>
            <dt>Published grader</dt>
            <dd>
              <code>{e.publishedGrader}</code>
            </dd>
          </>
        )}
        {e.publishedUserModel && (
          <>
            <dt>Published customer</dt>
            <dd>
              <code>{e.publishedUserModel}</code>
            </dd>
          </>
        )}
        {e.tags.length > 0 && (
          <>
            <dt>Tags</dt>
            <dd>{e.tags.join(', ')}</dd>
          </>
        )}
        <dt>Name in gg-eval</dt>
        <dd>
          <code>{e.id}</code>
        </dd>
      </dl>
      {e.note && <p className="eval-detail-note">{e.note}</p>}
      <Differs entry={e} />
      {result?.likely && (
        <YourRun
          result={result}
          title={result === runs[0] ? 'Your newest run' : 'Your newest run with a score'}
        />
      )}
      {e.published.length > 0 && <PublishedResults result={result} entry={e} />}
    </aside>
  );
}
