import {
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
  type Ref,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { createPortal } from 'react-dom';
import { placePopover } from './popover-list';

export interface TriggerProps {
  ref: Ref<HTMLButtonElement>;
  'aria-expanded': boolean;
  onClick: () => void;
  onKeyDown: (e: KeyboardEvent) => void;
}

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The button it opens from. Spread the props on it. */
  trigger: (props: TriggerProps) => ReactNode;
  children: ReactNode;
  className?: string;
}

/**
 * A panel that opens from a button, over everything else. It closes when the person presses Escape, clicks elsewhere or
 * moves the focus out, and gives the focus back to its button.
 */
export function Popover({ open, onOpenChange, trigger, children, className = '' }: Props) {
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<CSSProperties>({});

  useLayoutEffect(() => {
    const el = panel.current;
    if (!open || !el) return;
    // The browser's own top layer, so no panel or scroll area cuts it off.
    el.showPopover();
    const put = () => {
      const anchor = button.current?.getBoundingClientRect();
      if (!anchor) return;
      const { side, left, offset, maxHeight } = placePopover(
        anchor,
        { width: el.offsetWidth, height: el.scrollHeight },
        { width: window.innerWidth, height: window.innerHeight },
      );
      setPlace({ left, maxHeight, [side === 'below' ? 'top' : 'bottom']: offset });
    };
    put();
    const sizes = new ResizeObserver(put);
    sizes.observe(el);
    window.addEventListener('resize', put);
    window.addEventListener('scroll', put, true);
    return () => {
      sizes.disconnect();
      window.removeEventListener('resize', put);
      window.removeEventListener('scroll', put, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      const at = e.target as Node;
      if (!panel.current?.contains(at) && !button.current?.contains(at)) onOpenChange(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => {
      document.removeEventListener('pointerdown', outside);
    };
  }, [open, onOpenChange]);

  return (
    <>
      {trigger({
        ref: button,
        'aria-expanded': open,
        onClick: () => {
          onOpenChange(!open);
        },
        // The focus can be on the button while its panel is open.
        onKeyDown: (e) => {
          if (!open || e.key !== 'Escape') return;
          e.stopPropagation();
          onOpenChange(false);
        },
      })}
      {open &&
        // In the body, so that it takes nothing from where its button is: a heading's type, or a place in its text.
        createPortal(
          // biome-ignore lint/a11y/noStaticElementInteractions: it only listens for Escape and the focus leaving.
          <div
            ref={panel}
            popover="manual"
            className={`popover ${className}`}
            style={place}
            onKeyDown={(e) => {
              if (e.key !== 'Escape') return;
              e.stopPropagation();
              onOpenChange(false);
              button.current?.focus();
            }}
            onBlur={(e) => {
              const to = e.relatedTarget;
              if (to && !e.currentTarget.contains(to) && to !== button.current) onOpenChange(false);
            }}
          >
            {children}
          </div>,
          document.body,
        )}
    </>
  );
}
