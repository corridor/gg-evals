// From the OpenAI and Anthropic SDKs' own lists of models and Inspect's list of Google's. A model that isn't here yet
// is only left unnamed in a shared result.
const KNOWN = new Set(
  `
  claude-3-haiku claude-3-opus claude-3-haiku-latest claude-3-opus-latest
  claude-3-5-haiku claude-3-5-sonnet claude-3-5-haiku-latest claude-3-5-sonnet-latest
  claude-3-7-sonnet claude-3-7-sonnet-latest
  claude-haiku-4-5 claude-haiku-5-5
  claude-sonnet-4 claude-sonnet-4-5 claude-sonnet-4-6 claude-sonnet-5 claude-sonnet-5-5 claude-sonnet-5-6
  claude-opus-4 claude-opus-4-1 claude-opus-4-5 claude-opus-4-6 claude-opus-4-7 claude-opus-4-8
  claude-opus-5 claude-opus-5-5 claude-opus-5-6
  claude-fable-5 claude-fable-5-1 claude-fable-5-2 claude-mythos-5 claude-mythos-5-1 claude-mythos-5-2

  gpt-3.5-turbo gpt-3.5-turbo-0125 gpt-3.5-turbo-1106 gpt-3.5-turbo-16k
  gpt-4 gpt-4-0613 gpt-4-0125-preview gpt-4-1106-preview gpt-4-32k gpt-4-turbo gpt-4-turbo-preview
  gpt-4o gpt-4o-mini gpt-4o-search-preview gpt-4o-mini-search-preview chatgpt-4o-latest
  gpt-4.1 gpt-4.1-mini gpt-4.1-nano
  gpt-5 gpt-5-mini gpt-5-nano gpt-5-pro gpt-5-codex gpt-5-chat-latest
  gpt-5.1 gpt-5.1-codex gpt-5.1-codex-max gpt-5.1-chat-latest
  gpt-5.2 gpt-5.2-pro gpt-5.2-chat-latest gpt-5.3-chat-latest
  gpt-5.4 gpt-5.4-mini gpt-5.4-nano gpt-5.5 gpt-5.5-pro
  gpt-5.6-sol gpt-5.6-terra gpt-5.6-luna
  gpt-6-astra gpt-6-sol gpt-6-luna gpt-6.1-sol gpt-6.1-terra gpt-6.2-astra gpt-6.2-sol gpt-6.3-astra
  o1 o1-mini o1-preview o1-pro o3 o3-mini o3-pro o3-deep-research o4-mini o4-mini-deep-research
  codex-mini-latest

  gemini-1.5-flash gemini-1.5-flash-001 gemini-1.5-flash-002 gemini-1.5-flash-latest
  gemini-1.5-pro gemini-1.5-pro-001 gemini-1.5-pro-002 gemini-1.5-pro-latest
  gemini-2.0-flash gemini-2.0-flash-001 gemini-2.0-flash-exp gemini-2.0-flash-lite gemini-2.0-flash-lite-001
  gemini-2.5-flash gemini-2.5-flash-lite gemini-2.5-flash-preview-04-17 gemini-2.5-flash-preview-05-20
  gemini-2.5-pro gemini-2.5-pro-exp-03-25 gemini-2.5-pro-preview-03-25 gemini-2.5-pro-preview-05-06
  gemini-2.5-pro-preview-06-05
  gemini-3-flash-preview gemini-3-pro-preview gemini-3.1-flash-lite gemini-3.1-pro-preview
  gemini-3.5-flash gemini-3.5-flash-lite gemini-3.6-flash gemini-3.7-flash gemini-3.8-flash
  gemini-4-argon gemini-4-carbon gemini-4-hydrogen gemini-4-neon
  `
    .trim()
    .split(/\s+/),
);

/** Whether a model is surely a public one: a known name, alone or with a release's date as its provider writes it. */
export function isPublicModel(name: string): boolean {
  if (KNOWN.has(name)) return true;
  const dated = name.startsWith('claude-')
    ? /^(.+)-(\d{4})(\d\d)(\d\d)$/.exec(name)
    : /^(.+)-(\d{4})-(\d\d)-(\d\d)$/.exec(name);
  if (!dated) return false;
  const [, model = '', ...parts] = dated;
  const day = parts.join('-');
  const read = new Date(`${day}T00:00:00Z`);
  return (
    KNOWN.has(model) &&
    day > '2023' &&
    !Number.isNaN(read.getTime()) &&
    read.toISOString().startsWith(day)
  );
}
