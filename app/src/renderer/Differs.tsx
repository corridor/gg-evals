import type { CatalogEntry } from '../shared/api';
import { ChevronIcon } from './icons';

/** What differs from the published runs, for an eval where that is more than a sentence, folded away. */
export function Differs({ entry }: { entry: CatalogEntry | null }) {
  if (!entry?.differs) return null;
  return (
    <details className="disclosure">
      <summary className="pill">
        How a run here differs from the published ones
        <ChevronIcon />
      </summary>
      <p className="run-note">{entry.differs}</p>
    </details>
  );
}
