import { FIRST_LOOK, type PublishedScore } from '../shared/api';
import { otherModelText } from '../shared/other-model';
import { likelyText, modelOf, percent, scoreText, share, shortDate } from './format';
import { aboutTheSame, changeText, noScoreShort, type Pair } from './history';
import { ChevronIcon } from './icons';
import { RangeBar } from './RangeBar';
import { formatCount, Whole } from './ui';

interface Props {
  pair: Pair;
  /** The agent's name in a list of one eval's results, or the eval's in a list of one agent's. */
  name: string;
  /** A word after the name, such as "not saved". */
  tag?: string | null;
  /** Others' scores for the eval, best first. */
  published: PublishedScore[];
  onOpen: () => void;
}

/**
 * One agent on one eval: its newest score, where the whole eval's score likely is among the published ones with the run
 * before behind it, and whether it moved. A row that opens its history.
 */
export function PairRow({ pair, name, tag = null, published, onOpen }: Props) {
  const [newest, before] = pair.runs;
  if (!newest) return null;
  const scored = share(newest);
  const moved = before ? changeText(newest, before) : null;
  return (
    <button type="button" className="pair-row" onClick={onOpen}>
      <span className="pair-who">
        <span className="pair-name">
          <span className="pair-name-text" title={name}>
            {name}
          </span>
          {tag && <span className="chip">{tag}</span>}
        </span>
        <span className="pair-sub pair-model">
          <Whole>{modelOf(newest) ?? 'model not known'}</Whole>
        </span>
        <span className="pair-sub">
          {shortDate(newest.when)}
          {pair.runs.length > 1 && `, ${formatCount(pair.runs.length)} runs`}
        </span>
      </span>
      <span className="pair-score">
        {scored === null ? (
          <span className="pair-none">no score</span>
        ) : (
          <span className="number">{percent(scored)}</span>
        )}
      </span>
      <span className="pair-bar">
        <RangeBar result={newest} before={before} published={published} still />
      </span>
      <span className="pair-note">
        {scored === null ? (
          <span>{noScoreShort(newest)}</span>
        ) : (
          <>
            <span className="pair-count">
              {scoreText(newest)}
              {newest.likely && `, ${likelyText(newest.likely)}`}
            </span>
            {moved && (
              <span className={before && aboutTheSame(newest, before) ? '' : 'pair-moved'}>
                {moved}
              </span>
            )}
          </>
        )}
        {scored !== null && newest.graded < FIRST_LOOK && <span className="chip">first look</span>}
      </span>
      <span className="pair-go" aria-hidden="true">
        <ChevronIcon />
      </span>
      {newest.otherModel && (
        <span className="other-model">{otherModelText(newest.otherModel)}</span>
      )}
    </button>
  );
}
