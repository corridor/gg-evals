import path from 'node:path';
import type { Outcome } from '../shared/api';
import { addressProblem, isHere } from '../shared/connect';
import { absolutePath, InvalidArgument, plainName } from './args';
import { ASKING, askPerson } from './ask-person';
import { shownHost } from './connect-ipc';
import { splitCommand } from './engine-command';
import type { ToAgree } from './progress';

/** What the person has to see whole before they agree to it, so no more than the dialog shows. */
const MAX_COMMAND = 600;
const MAX_TEXT = 200;
const MAX_BODY = 5000;
/** Characters that show as nothing, or change how the ones around them show. */
const UNSEEN =
  /[\p{C}\p{Zl}\p{Zp}\u115f\u1160\u2800\u3164\uffa0]|\u034f|\u17b4|\u17b5|[\ufe00-\ufe0f]|[\u{e0100}-\u{e01ef}]/u;
const VARIABLE = /^[A-Z_][A-Z0-9_]*$/;

interface Question {
  message: string;
  detail: string;
  yes: string;
}

interface ToAdd {
  /** The engine's arguments, once the person agreed to them. */
  argv: string[];
  question: Question | null;
}

/** A command as the person is shown it: every argument as it is, with quotes around any that isn't one plain word. */
export const shownCommand = (command: string[]): string =>
  command
    .map((a) =>
      /^[\w@%+=:,./\\{}-]+$/.test(a) ? a : a.includes('"') ? JSON.stringify(a) : `"${a}"`,
    )
    .join(' ');

/** What the person is asked before evals start a command. Fails for one that the dialog couldn't show whole and as it is. */
function commandQuestion(repo: string, command: string[], folder: string, yes: string): Question {
  const shown = seen(shownCommand(command), 'command');
  const where = seen(path.join(path.basename(repo), folder), 'folder');
  if (shown.length > MAX_COMMAND || where.length > MAX_COMMAND)
    throw tooLong('command', MAX_COMMAND);
  return {
    message: 'Let evals start this command?',
    detail:
      `${shown}\n\nEvals that you run on this agent start it once for each question, in ${where}, ` +
      'with your own rights and environment. Only agree if you know what it does.',
    yes,
  };
}

/** What the person is asked before a run, or null for what can't be shown to them as it is. */
export function runQuestion(repo: string, what: ToAgree): Question | null {
  if ('address' in what) return sendQuestion(what.address, what.variables);
  try {
    return commandQuestion(repo, what.command, what.folder, 'Start It');
  } catch (err) {
    if (err instanceof InvalidArgument) return null;
    throw err;
  }
}

/** What the person is asked before evals send questions to an address, by what the main process knows of it. */
function sendQuestion(address: string, variables: string[]): Question {
  const keys =
    variables.length > 0
      ? ` With each goes the key in ${variables.join(' and ')}, from your environment.`
      : '';
  return {
    message: `Send evals' questions to ${shownHost(address)}?`,
    detail:
      `Evals that you run on this agent send their questions to ${address}.${keys} ` +
      'Only agree to an address you trust with them.',
    yes: 'Send Them There',
  };
}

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
    const folder = text(o.folder, 'folder');
    const full = path.join(repo, folder);
    if (path.isAbsolute(folder) || path.relative(repo, full).split(path.sep)[0] === '..')
      throw new InvalidArgument('The folder has to be inside the repository.');
    const folders = folder === '' ? [] : [`--folder=${folder}`];
    return {
      argv: ['add-command', where, ...folders, ...answers, '--', name, ...command],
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
  // Its lines are the person's own, and the engine takes it for JSON or not at all.
  if (typeof o.body !== 'string' || o.body.length > MAX_BODY)
    throw new InvalidArgument('The JSON to send is missing or too long.');
  const body = o.body.trim();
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
      ...(body === '' ? [] : [`--body=${body}`]),
      ...answers,
      ...(variable === '' ? [] : [`--key-from=${variable}`]),
      ...(asks ? ['--agreed'] : []),
      '--',
      name,
      address,
    ],
    question: asks ? sendQuestion(address, variable === '' ? [] : [variable]) : null,
  };
}

/** Saves an agent that the page describes, once the person agreed to what it starts or where it sends questions. */
export async function addOther(
  repo: string,
  input: unknown,
  save: (argv: string[]) => Promise<Outcome<null>>,
): Promise<Outcome<null>> {
  let add: ToAdd;
  try {
    add = toAdd(repo, input);
  } catch (err) {
    if (err instanceof InvalidArgument) return { ok: false, reason: 'invalid', error: err.message };
    throw err;
  }
  if (add.question) {
    const agreed = await askPerson(add.question);
    if (agreed === null) return ASKING;
    if (!agreed) return { ok: false, reason: 'cancelled', error: 'Not saved.' };
  }
  return save(add.argv);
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
