import type { ReactNode } from 'react';
import type { AgentHelp, FindResult } from '../shared/api';
import { AddHelp } from './AddHelp';
import { folderName } from './format';
import { Whole } from './ui';

/** Whether gg-eval found agents, none saved yet, and none that it can say is the person's own. */
export const nothingSure = ({ found, listed }: FindResult): boolean =>
  listed.length === 0 && found.length > 0 && found.every((a) => a.sure === false);

/** What to do when what was found may well not be the person's agent, before the list of it. */
export function NothingSure({
  repo,
  help,
  onChoose,
  more,
  onAccept,
}: {
  repo: string;
  help: AgentHelp | null;
  onChoose?: () => void;
  more?: ReactNode;
  onAccept?: (name: string) => void;
}) {
  return (
    <AddHelp repo={repo} help={help} others onChoose={onChoose} more={more} onAccept={onAccept}>
      <h2>
        gg-eval isn&apos;t sure which agent is yours in <Whole>{folderName(repo)}</Whole>
      </h2>
      <p>What it found by itself is below, with why each may not be the one.</p>
    </AddHelp>
  );
}
