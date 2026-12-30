import type { CatalogEntry, Status } from '../shared/api';
import { evalNeed } from './needs';

/** Which model an eval needs that the person may not have, before they choose it. */
export function NeedLine({ entry, status }: { entry: CatalogEntry; status: Status | null }) {
  const need = evalNeed(entry, status);
  return need && <span className={`eval-need${need.missing ? ' missing' : ''}`}>{need.say}</span>;
}
