import type { Outcome } from '../shared/api';
import { type ToAdd, toAdd } from './agent-to-add';
import { InvalidArgument } from './args';
import { ASKING, askPerson } from './ask-person';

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
