// What the page says of an agent, checked, and what the person is asked about it. Without Electron, so that a test can
// use it with the real engine.
import fs from 'node:fs';
import path from 'node:path';
import { addressProblem, isHere } from '../shared/connect';
import { absolutePath, InvalidArgument, plainName } from './args';
import { splitCommand } from './engine-command';
import type { CodeFrom, ToAgree } from './progress';

/** What the person has to see whole before they agree to it, so no more than the dialog shows. */
const MAX_COMMAND = 600;
const MAX_TEXT = 200;
const MAX_BODY = 5000;
/** Characters that show as nothing, or change how the ones around them show. */
const UNSEEN =
  /[\p{C}\p{Zl}\p{Zp}\u115f\u1160\u2800\u3164\uffa0]|\u034f|\u17b4|\u17b5|[\ufe00-\ufe0f]|[\u{e0100}-\u{e01ef}]/u;
const VARIABLE = /^[A-Z_][A-Z0-9_]*$/;

export interface Question {
  message: string;
  detail: string;
  yes: string;
}

export interface ToAdd {
  /** The engine's arguments, once the person agreed to them. */
  argv: string[];
  question: Question | null;
}

/** What a host looks like in the question. A long one keeps its end, which is what says whose it is. */
export function shownHost(address: string): string {
  const { host } = new URL(address);
  return host.length <= 80 ? host : `${host.slice(0, 30)}…${host.slice(-45)}`;
}

/** A command as the person is shown it: every argument as it is, with quotes around any that isn't one plain word. */
export const shownCommand = (command: string[]): string =>
  command
    .map((a) =>
      /^[\w@%+=:,./\\{}-]+$/.test(a) ? a : a.includes('"') ? JSON.stringify(a) : `"${a}"`,
    )
    .join(' ');

/** What the person is asked before evals start a command. Fails for one that the dialog couldn't show whole and as it is. */
function commandQuestion(
  repo: string,
  command: string[],
  folder: string,
  yes: string,
  why: 'run' | 'try' = 'run',
): Question {
  const shown = seen(shownCommand(command), 'command');
  const where = seen(path.join(path.basename(repo), folder), 'folder');
  if (shown.length > MAX_COMMAND || where.length > MAX_COMMAND)
    throw tooLong('command', MAX_COMMAND);
  return {
    message: why === 'try' ? 'Start this command?' : 'Let evals start this command?',
    detail:
      `${shown}\n\n${why === 'try' ? 'It starts for your question, and evals' : 'Evals'} that you run on this agent ` +
      `start it once for each question, in ${where}, with your own rights and environment. ` +
      'Only agree if you know what it does.',
    yes,
  };
}

/**
 * What the person is asked before a run or a question of their own, or null for what can't be shown to them as it is.
 * Either way it is for both, as the engine remembers it for both.
 */
export function agreeQuestion(repo: string, what: ToAgree, why: 'run' | 'try'): Question | null {
  if ('address' in what) return sendQuestion(what.address, what.variables, why);
  if (!('command' in what)) return folderQuestion(what);
  try {
    const question = commandQuestion(repo, what.command, what.folder, 'Start It', why);
    const { codeFrom, alsoFrom } = what;
    // One question that says both.
    const also =
      codeFrom === undefined
        ? []
        : [
            `${runsCode({ codeFrom, alsoFrom })}, which you agree to for the folder's other agents too:`,
            shownPaths({ codeFrom, alsoFrom }),
          ];
    const each = what.remembered === false ? [CANT_REMEMBER] : [];
    return { ...question, detail: [question.detail, ...also, ...each].join('\n\n') };
  } catch (err) {
    if (err instanceof InvalidArgument) return null;
    throw err;
  }
}

const CANT_REMEMBER =
  "gg-eval can't remember your answer for this folder, as the system doesn't say when it was made, so it asks each time.";

/** What the person is asked before the first run or question that runs a folder's code. */
function folderQuestion(what: CodeFrom & { remembered?: false }): Question {
  return {
    message: `${runsCode(what)}.`,
    detail:
      `${shownPaths(what)}\n\nThat code can have your own rights and environment, so only agree if you trust what ` +
      `is there. ${what.remembered === false ? CANT_REMEMBER : 'gg-eval asks once for each folder.'}`,
    yes: 'Run It',
  };
}

const folders = ({ codeFrom, alsoFrom }: CodeFrom): string[] =>
  alsoFrom === undefined ? [codeFrom] : [codeFrom, alsoFrom];

const runsCode = (what: CodeFrom): string =>
  `Running this agent runs code from ${folders(what)
    .map((f) => shownPath(path.basename(f) || f))
    .join(' and ')} on this computer`;

const shownPaths = (what: CodeFrom): string => folders(what).map(shownPath).join('\n');

/** A folder that is already there can have any name, so what doesn't show in it is written out. */
const shownPath = (folder: string): string =>
  [...folder]
    .map((c) => (UNSEEN.test(c) ? `\\u{${(c.codePointAt(0) ?? 0).toString(16)}}` : c))
    .join('');

/** What the person is asked before questions go to an address, by what the main process knows of it. */
function sendQuestion(address: string, variables: string[], why: 'run' | 'try' = 'run'): Question {
  const keys =
    variables.length > 0
      ? ` With each goes the key in ${variables.join(' and ')}, from your environment.`
      : '';
  return {
    message: `Send ${why === 'try' ? 'your question' : "evals' questions"} to ${shownHost(address)}?`,
    detail:
      (why === 'try'
        ? `Your question goes to ${address}, and so do those of evals that you run on this agent.`
        : `Evals that you run on this agent send their questions to ${address}.`) +
      `${keys} Only agree to an address you trust with them.`,
    yes: why === 'try' ? 'Send It There' : 'Send Them There',
  };
}

/** Where the engine asks an address like OpenAI's: the same as HttpAgent.address in its agents.py. */
export const chatAddress = (address: string): string =>
  `${address.replace(/\/+$/, '').replace(/\/chat\/completions$/, '')}/chat/completions`;

/** An agent that the page describes, checked, with what the person has to agree to before it is saved. */
export function toAdd(repo: string, input: unknown): ToAdd {
  if (typeof input !== 'object' || input === null || Array.isArray(input))
    throw new InvalidArgument('That is not an agent.');
  const o = input as Record<string, unknown>;
  const name = seen(plainName(o.name, 'name'), 'name');
  const answer = text(o.answer, 'place of the answer');
  const answers = answer === '' ? [] : [`--answer=${answer}`];
  const where = `--repo=${absolutePath(repo)}`;
  if (o.type === 'command') {
    const command = words(text(o.command, 'command', MAX_COMMAND));
    const { folder, real } = realFolder(repo, text(o.folder, 'folder'));
    const folders = folder === '' ? [] : [`--folder=${folder}`];
    return {
      // The engine saves nothing if a link leads elsewhere by the time the person has answered.
      argv: [
        ...['add-command', where, ...folders, `--agreed-folder=${real}`, ...answers],
        ...['--', name, ...command],
      ],
      question: commandQuestion(repo, command, folder, 'Save This Command'),
    };
  }
  if (o.type !== 'http') throw new InvalidArgument('gg-eval has no such kind of agent.');
  const typed = text(o.address, 'web address', 2000);
  const problem = addressProblem(typed);
  if (problem) throw new InvalidArgument(problem);
  // As the browser reads it, which is what the person is shown. With its last slash, which some addresses need.
  const address = new URL(typed).href;
  const model = text(o.model, 'model');
  const body = o.body === null ? null : jsonObject(o.body);
  const variable = text(o.variable, 'variable');
  if (variable !== '' && !VARIABLE.test(variable))
    // Without what it was, which can be the key.
    throw new InvalidArgument(
      'Write the name of the environment variable, such as MY_API_KEY, and not the key itself.',
    );
  const asks = !isHere(address) || variable !== '';
  return {
    argv: [
      'add-http',
      where,
      ...(model === '' ? [] : [`--model=${model}`]),
      ...(body === null ? [] : [`--body=${body}`]),
      ...answers,
      ...(variable === '' ? [] : [`--key-from=${variable}`]),
      '--',
      name,
      address,
    ],
    question: asks
      ? sendQuestion(
          body === null ? chatAddress(address) : address,
          variable === '' ? [] : [variable],
        )
      : null,
  };
}

function text(value: unknown, what: string, most = MAX_TEXT): string {
  if (typeof value !== 'string') throw new InvalidArgument(`The ${what} is missing.`);
  if (value.length > most) throw tooLong(what, most);
  return seen(value.trim(), what);
}

const tooLong = (what: string, most: number) =>
  new InvalidArgument(
    `The ${what} is longer than ${String(most)} characters. Write a longer one in gg-eval.yaml by hand.`,
  );

/** Where a folder of the repository really is in it, as it can be a link: that is what is shown, and saved. */
function realFolder(repo: string, typed: string): { folder: string; real: string } {
  if (!path.isAbsolute(typed)) {
    try {
      const real = fs.realpathSync.native(path.join(repo, typed));
      const inside = path.relative(fs.realpathSync.native(repo), real);
      if (
        fs.statSync(real).isDirectory() &&
        !path.isAbsolute(inside) &&
        inside.split(path.sep)[0] !== '..'
      )
        return { folder: inside.split(path.sep).join('/'), real };
    } catch {
      // Said below.
    }
  }
  throw new InvalidArgument('The folder it runs in has to be one in the repository.');
}

/** The person's own JSON, as they wrote it. Never another way of asking than the one they chose. */
function jsonObject(value: unknown): string {
  if (typeof value !== 'string' || value.length > MAX_BODY)
    throw new InvalidArgument('The JSON to send is missing or too long.');
  try {
    const read: unknown = JSON.parse(value);
    if (typeof read === 'object' && read !== null && !Array.isArray(read)) return value.trim();
  } catch {
    // Said below.
  }
  throw new InvalidArgument(
    'The JSON to send has to be an object, such as {"question": "{question}"}.',
  );
}

function seen(value: string, what: string): string {
  if (UNSEEN.test(value))
    throw new InvalidArgument(`The ${what} has a character that doesn't show. Type it again.`);
  return value;
}

function words(command: string): string[] {
  if (command === '') throw new InvalidArgument('Enter the command that starts your agent.');
  try {
    return splitCommand(command);
  } catch {
    throw new InvalidArgument("The command has a quote that isn't closed.");
  }
}
