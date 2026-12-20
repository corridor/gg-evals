import { folderName } from './format';

interface Props {
  repo: string | null;
  recent: string[];
  onPick: (repo: string) => void;
  onChoose: () => void;
}

export function RepoBar({ repo, recent, onPick, onChoose }: Props) {
  return (
    <header className="repo-bar">
      <label className="repo-label" htmlFor="repo">
        Repository
      </label>
      {recent.length > 0 ? (
        <select
          id="repo"
          value={repo ?? ''}
          onChange={(e) => {
            onPick(e.target.value);
          }}
          title={repo ?? undefined}
        >
          {repo === null && <option value="">Choose a repository</option>}
          {recent.map((p) => (
            <option key={p} value={p}>
              {folderName(p)} — {p}
            </option>
          ))}
        </select>
      ) : (
        <span id="repo" className="muted">
          None chosen yet
        </span>
      )}
      <button type="button" onClick={onChoose}>
        Choose folder…
      </button>
    </header>
  );
}
