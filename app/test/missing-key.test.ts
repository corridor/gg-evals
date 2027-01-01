import { describe, expect, it } from 'vitest';
import { engineArgs, InvalidArgument } from '../src/main/args';
import { agentModelGroups } from '../src/renderer/agent-model';
import { canAddKey, missingKeyText, ownModelOnKey } from '../src/renderer/missing-key';
import type { KeyProvider, MissingKey, Status } from '../src/shared/api';

const OPENAI: MissingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY', model: 'gpt-4.1' };
const GOOGLE: MissingKey = { provider: 'Google', variable: 'GOOGLE_API_KEY', model: 'gemini-2.5' };
const status = (more: Partial<KeyProvider> = {}, variable = 'OPENAI_API_KEY') =>
  ({
    clis: {
      claude: { found: false, version: null, signedIn: null, billing: null },
      codex: { found: false, version: null, signedIn: null, billing: null },
    },
    keys: [
      {
        ...{ provider: 'openai', title: 'OpenAI', variable, set: true, payer: 'api_key' },
        ...{ problem: null, models: [], from: 'app', ...more },
      },
    ],
    local: [],
  }) as unknown as Status;
const agent = (missingKey: MissingKey, type = 'langgraph') => ({ type, model: null, missingKey });

describe('an agent without a key of its own', () => {
  it('runs on its own model with the key that was added', () => {
    expect(ownModelOnKey(agent(OPENAI), status())).toBe('openai/gpt-4.1');
    const listed = status({ models: ['openai/gpt-4.1', 'openai/gpt-9'] });
    const groups = agentModelGroups(listed, null, null, 'openai/gpt-4.1');
    // Each once, and its code as it is can still be chosen.
    expect(groups.flatMap((g) => g.choices).map((c) => c.value)).toEqual([
      'openai/gpt-4.1',
      '',
      'openai/gpt-9',
    ]);
  });

  it('does so only with a key and a model that gg-eval can use for it', () => {
    const none = (a: ReturnType<typeof agent>, s: Status | null, on: 'local' | null = null) => {
      expect(ownModelOnKey(a, s, on)).toBeNull();
    };
    none(agent(OPENAI), null);
    none(agent(OPENAI), status({ set: false, from: null }));
    none(agent(OPENAI), status({ from: 'shell' }));
    none(agent(OPENAI), status({ payer: 'plan' }));
    none(agent(OPENAI), status({ problem: 'No.' }));
    none(agent(OPENAI), status(), 'local');
    none(agent({ ...OPENAI, model: null }), status());
    none(agent(OPENAI, 'command'), status());
    none(agent(GOOGLE), status({ provider: 'google' }, 'GOOGLE_API_KEY'));
  });

  it('is told only of what helps', () => {
    const none = status({ set: false, from: null });
    expect(missingKeyText(OPENAI, none)).toMatch(/fail\. Add one, or choose another model\.$/);
    expect(missingKeyText({ ...OPENAI, model: null }, none)).toContain('or set OPENAI_API_KEY');
    // Only where the key would be used.
    expect(canAddKey(agent(OPENAI), none)).toBe(true);
    expect(canAddKey(agent(OPENAI), status())).toBe(false);
    expect(canAddKey(agent(OPENAI), none, 'local')).toBe(false);
    expect(canAddKey(agent({ ...OPENAI, model: null }), none)).toBe(false);
    expect(canAddKey(agent(GOOGLE), none)).toBe(false);
    expect(missingKeyText({ ...OPENAI, model: null }, status())).toContain('run it on your key');
    // gg-eval can't answer calls in Google's own format.
    for (const s of [none, status({}, 'GOOGLE_API_KEY')])
      expect(missingKeyText(GOOGLE, s)).toMatch(/fail\. To fix that, set GOOGLE_API_KEY/);
    for (const s of [none, status()])
      expect(missingKeyText(OPENAI, s, { runOn: 'local' })).toMatch(/a model on this computer\.$/);
  });

  it('is asked a question on that model too', () => {
    const args = engineArgs.tryAgent('/repo', 'bot', 'Hi?', null, 'openai/gpt-4.1');
    expect(args).toContain('--agent-model=openai/gpt-4.1');
    expect(() => engineArgs.tryAgent('/repo', 'bot', 'Hi?', null, 3)).toThrow(InvalidArgument);
  });
});
