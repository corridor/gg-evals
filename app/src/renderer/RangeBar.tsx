import type { CSSProperties } from 'react';
import type { RunResult } from '../shared/api';
import { rangeLabel, share } from './format';

const at = (fraction: number) => `${String(Math.min(1, Math.max(0, fraction)) * 100)}%`;

function band([low, high]: [number, number]): CSSProperties {
  return { left: at(low), width: at(high - low) };
}

/**
 * 0 to 100% of the whole eval: a band from the low to the high end of where the score likely is, and a mark at
 * the share that was scored. A narrow band can be trusted; a wide one is a first look. The run before, when
 * given, is drawn faintly behind, so overlapping bands say the change may be chance.
 */
export function RangeBar({ result, before }: { result: RunResult; before?: RunResult }) {
  const scored = share(result);
  return (
    <div className="range" role="img" aria-label={rangeLabel(result, before)}>
      {before?.likely && <span className="range-band range-before" style={band(before.likely)} />}
      {result.likely && <span className="range-band" style={band(result.likely)} />}
      {scored !== null && <span className="range-mark" style={{ left: at(scored) }} />}
    </div>
  );
}
