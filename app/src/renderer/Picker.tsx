import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import { CheckIcon, ChevronIcon } from './icons';
import { Popover } from './Popover';
import { activeIndex, matches, moveActive } from './popover-list';

export interface PickerItem {
  value: string;
  label: string;
  hint?: string;
  /** Drawn at the end of the row. */
  aside?: ReactNode;
}

interface Props {
  /** What it picks, for screen readers: "Agent", "Tasks". */
  name: string;
  /** What the button shows. */
  label: ReactNode;
  items: PickerItem[];
  selected: string | null;
  onPick: (value: string) => void;
  /** Show the search box from the start. Without it, typing still filters, and the box appears. */
  searchable?: boolean;
  className?: string;
  icon?: ReactNode;
  disabled?: boolean;
  /** Below the list. `close` shuts the popover. */
  footer?: (close: () => void) => ReactNode;
}

/**
 * A button that opens a list to pick from. Typing filters it, the arrows, Home and End move through it, Enter picks, and
 * Escape closes it.
 */
export function Picker(props: Props) {
  const { name, label, selected, className = 'pill', icon, disabled } = props;
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  const said = props.items.find((i) => i.value === selected)?.label;

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      className="picker"
      trigger={({ ref, onClick, onKeyDown, ...aria }) => (
        <button
          {...aria}
          ref={(el) => {
            button.current = el;
            if (typeof ref === 'object' && ref) ref.current = el;
          }}
          type="button"
          className={className}
          aria-haspopup="listbox"
          aria-label={said ? `${name}: ${said}` : name}
          disabled={disabled}
          onClick={onClick}
          onKeyDown={(e) => {
            onKeyDown(e);
            if (!open && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
              e.preventDefault();
              setOpen(true);
            }
          }}
        >
          {icon}
          <span className="picker-label">{label}</span>
          <ChevronIcon />
        </button>
      )}
    >
      <PickerList {...props} close={close} />
    </Popover>
  );
}

function PickerList({
  name,
  items,
  selected,
  onPick,
  searchable,
  footer,
  close,
}: Props & { close: () => void }) {
  const [query, setQuery] = useState('');
  const shown = items.filter((i) => matches(`${i.label} ${i.hint ?? ''}`, query));
  // By value, so the same row stays active when the items change under it.
  const [activeValue, setActiveValue] = useState<string | null>(selected);
  const active = activeIndex(
    shown.map((i) => i.value),
    activeValue,
  );
  const setActive = (i: number) => {
    setActiveValue(shown[i]?.value ?? null);
  };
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

  const pick = (item: PickerItem | undefined) => {
    if (!item) return;
    onPick(item.value);
    close();
  };

  return (
    <>
      <input
        ref={search}
        type="text"
        role="combobox"
        aria-expanded="true"
        aria-controls={id}
        aria-activedescendant={shown[active] ? `${id}-${String(active)}` : undefined}
        aria-label={`Filter: ${name}`}
        className={searchable || query ? 'picker-search' : 'picker-search visually-hidden'}
        placeholder="Type to filter"
        autoComplete="off"
        spellCheck={false}
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setActiveValue(null);
        }}
        onKeyDown={(e) => {
          const to = moveActive(e.key, active, shown.length);
          if (to !== null) {
            e.preventDefault();
            setActive(to);
          } else if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
            // Its form must not be sent by picking from a list in it.
            e.preventDefault();
            pick(shown[active]);
          }
        }}
      />
      <div ref={list} id={id} role="listbox" aria-label={name} className="picker-list">
        {shown.map((item, i) => (
          // biome-ignore lint/a11y/useKeyWithClickEvents: the keys go to the search box, which names the active row.
          <div
            key={item.value}
            id={`${id}-${String(i)}`}
            data-row={i}
            role="option"
            // The search box keeps the focus; the row is marked with aria-activedescendant.
            tabIndex={-1}
            aria-selected={item.value === selected}
            className={`picker-row${i === active ? ' active' : ''}`}
            onPointerMove={() => {
              setActive(i);
            }}
            onMouseDown={(e) => {
              e.preventDefault();
            }}
            onClick={() => {
              pick(item);
            }}
          >
            <span className="picker-tick">{item.value === selected && <CheckIcon />}</span>
            <span className="picker-text">
              <span className="picker-name">{item.label}</span>
              {item.hint && <span className="picker-hint">{item.hint}</span>}
            </span>
            {item.aside}
          </div>
        ))}
        {shown.length === 0 && <p className="picker-none">Nothing matches</p>}
      </div>
      {footer && <div className="picker-foot">{footer(close)}</div>}
    </>
  );
}
