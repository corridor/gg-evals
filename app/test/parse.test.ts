import { describe, expect, it } from 'vitest';
import {
  parseCatalog,
  parseFind,
  parseModels,
  parsePropose,
  parseResults,
  parseRun,
  parseShow,
  parseStatus,
  parseSuggest,
  parseTry,
  ShapeError,
} from '../src/main/parse';

const run = {
  eval: 'simpleqa_verified',
  agent: 'research',
  when: '2026-12-20T10:00:00+00:00',
  scores: { incorrect: 1, not_attempted: 1, correct: 3 },
  graded: 5,
  likely: [0.23, 0.88],
  errors: [],
  grader: 'claude-code/sonnet',
  published_grader: 'openai/gpt-4.1-2025-04-14',
  note: null,
  agent_tokens: null,
  grader_tokens: 567,
  full_run_tokens: 99999,
  eval_tasks: 1000,
  log: '/repo/.gg-eval/logs/x.eval',
};

describe('parseRun', () => {
  it('reads a run with no grader and a customer, as τ²-bench gives it', () => {
    const r = parseRun({
      ...run,
      grader: null,
      grader_tokens: null,
      user_model: 'openai/gpt-4.1-2025-04-14',
      published_user_model: 'openai/gpt-4.1-2025-04-14',
      user_tokens: 12345,
    });
    expect(r.grader).toBeNull();
    expect(r.graderTokens).toBeNull();
    expect(r.userModel).toBe('openai/gpt-4.1-2025-04-14');
    expect(r.userTokens).toBe(12345);
  });

  it('reads a run from an engine before τ²-bench as having no customer', () => {
    const r = parseRun(run);
    expect(r.userModel).toBeNull();
    expect(r.publishedUserModel).toBeNull();
    expect(r.userTokens).toBeNull();
  });

  it('refuses a grader that is not text or null', () => {
    expect(() => parseRun({ ...run, grader: 5 })).toThrow(/grader/);
    expect(() => parseRun({ ...run, user_tokens: -1 })).toThrow(/user_tokens/);
  });

  it('reads a run and puts correct first, keeping the order of the rest', () => {
    const r = parseRun(run);
    expect(r.scores.map((s) => s.name)).toEqual(['correct', 'incorrect', 'not_attempted']);
    expect(r.scores[0]).toEqual({ name: 'correct', count: 3 });
    expect(r.agentTokens).toBeNull();
    expect(r.fullRunTokens).toBe(99999);
    expect(r.publishedGrader).toBe('openai/gpt-4.1-2025-04-14');
  });

  it('reads why tasks failed, which an older engine leaves out', () => {
    const failure = { reason: 'It stopped.', help: null, tasks: 1, error: 'x' };
    const r = parseRun({ ...run, failures: [failure], not_run: 6 });
    expect([r.failures, r.notRun]).toEqual([[failure], 6]);
    const old = parseRun(run);
    expect([old.failures, old.notRun]).toEqual([undefined, undefined]);
    expect(() => parseRun({ ...run, failures: [{ ...failure, reason: 3 }] })).toThrow(ShapeError);
  });

  it('keeps scores of other evals as they come', () => {
    expect(parseRun({ ...run, scores: { pass: 2, fail: 3 } }).scores).toEqual([
      { name: 'pass', count: 2 },
      { name: 'fail', count: 3 },
    ]);
  });

  it('reads when and the likely range, which is null when nothing was graded', () => {
    const r = parseRun(run);
    expect(r.when).toBe('2026-12-20T10:00:00+00:00');
    expect(r.likely).toEqual([0.23, 0.88]);
    expect(parseRun({ ...run, likely: null }).likely).toBeNull();
  });

  it.each([[[0.9, 0.1]], [[0.2, 1.5]], [[0.2]], ['23% to 88%'], [[-0.1, 0.5]]])(
    'refuses likely %j',
    (bad) => {
      expect(() => parseRun({ ...run, likely: bad })).toThrow(/likely/);
    },
  );

  it('refuses the wrong types', () => {
    expect(() => parseRun({ ...run, when: 1734688800 })).toThrow(/when/);
    expect(() => parseRun({ ...run, scores: [3, 1] })).toThrow(ShapeError);
    expect(() => parseRun({ ...run, scores: { correct: '3' } })).toThrow(/scores.correct/);
    expect(() => parseRun({ ...run, graded: -1 })).toThrow(ShapeError);
    expect(() => parseRun({ ...run, log: undefined })).toThrow(/log/);
    expect(() => parseRun(null)).toThrow(ShapeError);
  });
});

describe("a run's tasks", () => {
  const tasks = [
    { id: '17', outcome: 'correct' },
    { id: '4', outcome: 'not_attempted' },
    { id: 'abc', outcome: 'error' },
    { id: '9', outcome: 'not_graded' },
  ];

  it('reads each task, its outcome and its epoch', () => {
    expect(parseRun({ ...run, tasks }).tasks?.[0]).toEqual({
      id: '17',
      outcome: 'correct',
      epoch: null,
    });
    const epochs = [
      { id: '17', outcome: 'correct', epoch: 1 },
      { id: '17', outcome: 'incorrect', epoch: 2 },
    ];
    expect(parseRun({ ...run, tasks: epochs }).tasks?.map((t) => t.epoch)).toEqual([1, 2]);
    expect(parseRun({ ...run, tasks: [] }).tasks).toEqual([]);
  });

  it('reads tasks that are null or missing as not known, for a result kept before them', () => {
    expect(parseRun({ ...run, tasks: null }).tasks).toBeNull();
    expect(parseRun(run).tasks).toBeNull();
  });

  it.each([
    ['not a list', { a: 1 }, /tasks should be a list/],
    ['a task that is not an object', ['17'], /tasks\[0\] should be an object/],
    ['an id that is not text', [{ id: 17, outcome: 'correct' }], /tasks\[0\]\.id/],
    ['an outcome the engine never gives', [{ id: '1', outcome: 'right' }], /tasks\[0\]\.outcome/],
    ['an epoch of 0', [{ id: '1', outcome: 'correct', epoch: 0 }], /tasks\[0\]\.epoch/],
    ['an epoch that is not a whole number', [{ id: '1', outcome: 'correct', epoch: 1.5 }], /epoch/],
    [
      'an id past the length the engine allows',
      [{ id: 'x'.repeat(1001), outcome: 'correct' }],
      /id/,
    ],
    [
      'a task twice',
      [
        { id: '1', outcome: 'correct' },
        { id: '1', outcome: 'error' },
      ],
      /each task once/,
    ],
    [
      'epochs on some tasks only',
      [
        { id: '1', outcome: 'correct', epoch: 1 },
        { id: '2', outcome: 'error' },
      ],
      /every task or none/,
    ],
  ])('refuses %s', (_, bad, error) => {
    expect(() => parseRun({ ...run, tasks: bad })).toThrow(error);
  });

  it('names the result whose tasks are wrong in a list of them', () => {
    // Python counts characters, not UTF-16 units: 600 emoji is 600 long, under the engine's 1000.
    const emoji = '\u{1F600}'.repeat(600);
    expect(parseRun({ ...run, tasks: [{ id: emoji, outcome: 'correct' }] }).tasks?.[0]?.id).toBe(
      emoji,
    );
    expect(() =>
      parseRun({ ...run, tasks: [{ id: 'x'.repeat(1001), outcome: 'correct' }] }),
    ).toThrow(/at most 1000/);
    expect(() => parseResults([run, { ...run, tasks: [{ id: '1' }] }])).toThrow(
      /results\[1\]\.tasks\[0\]\.outcome/,
    );
  });
});

describe('parseResults', () => {
  it('reads a list of runs and names the one that is wrong', () => {
    expect(parseResults([run, { ...run, agent: 'other' }]).map((r) => r.agent)).toEqual([
      'research',
      'other',
    ]);
    expect(parseResults([])).toEqual([]);
    expect(() => parseResults([run, { ...run, when: null }])).toThrow(/results\[1\]\.when/);
    expect(() => parseResults(run)).toThrow(ShapeError);
  });
});

describe('parseModels', () => {
  it("keeps a provider's own names that can go on a command line, and no other", () => {
    const names = ['openai/gpt-7', 'anthropic/x', 'openai/a b', 'openai/--x;', '--grader=x', 'x'];
    const said = {
      keys: { openai: names, google: [] },
      failed: ['deepseek'],
      clis: { codex: ['codex/gpt-7', 'codex/a/b', 'claude-code/opus'] },
    };
    expect(parseModels(said)).toEqual({
      keys: { openai: ['openai/gpt-7'], google: [] },
      failed: ['deepseek'],
      clis: { codex: ['codex/gpt-7'] },
    });
    const many = Array.from({ length: 1500 }, (_, i) => `openai/m${String(i)}`);
    expect(parseModels({ ...said, keys: { openai: many } }).keys.openai).toHaveLength(1000);
    for (const wrong of [null, [], {}, { ...said, keys: { openai: 'gpt-7' } }])
      expect(() => parseModels(wrong)).toThrow(ShapeError);
  });
});

describe('parseStatus', () => {
  const claude = { found: true, version: '2.1.354 (Claude Code)', signed_in: true };
  const codex = { found: false, version: null, signed_in: null };

  it('reads whether each CLI can be used', () => {
    expect(parseStatus({ version: '0.1.0', clis: { claude, codex } })).toEqual({
      version: '0.1.0',
      clis: {
        claude: {
          found: true,
          version: '2.1.354 (Claude Code)',
          signedIn: true,
          billing: null,
        },
        codex: { found: false, version: null, signedIn: null, billing: null },
      },
      agentKeyProblem: null,
      agentKeyFrom: null,
      keys: [],
      local: [],
    });
  });

  it('reads who pays, which keys are set and what runs on this computer, and nothing more of a key', () => {
    const status = parseStatus({
      version: '0.1.0',
      clis: { claude: { ...claude, billing: 'api_key' }, codex },
      agent_key_problem: "ANTHROPIC_API_KEY isn't set.",
      keys: [
        {
          provider: 'openai',
          title: 'OpenAI',
          variable: 'OPENAI_API_KEY',
          set: true,
          payer: 'elsewhere',
          problem: 'Why.',
          models: ['openai/gpt-6.2-sol'],
          value: 'made-up-key',
          source: 'dotenv',
          instead_of: null,
        },
      ],
      local: [
        { name: 'Ollama', address: '127.0.0.1:11434', models: ['ollama/qwen4:8b'], problem: null },
        {
          name: 'Server on port 8000',
          address: '127.0.0.1:8000',
          models: [],
          problem: 'Why.',
          needs_key: true,
        },
      ],
    });
    expect(status.clis.claude.billing).toBe('api_key');
    expect(status.agentKeyProblem).toBe("ANTHROPIC_API_KEY isn't set.");
    const from = (agent_key_source: unknown) =>
      parseStatus({ version: '1', clis: { claude, codex }, agent_key_source }).agentKeyFrom;
    expect(['app', 'environment', 'dotenv', null].map(from)).toEqual([
      ...['app', 'shell', 'dotenv', null],
    ]);
    expect(status.keys).toEqual([
      {
        provider: 'openai',
        title: 'OpenAI',
        variable: 'OPENAI_API_KEY',
        set: true,
        payer: 'elsewhere',
        problem: 'Why.',
        models: ['openai/gpt-6.2-sol'],
        from: 'dotenv',
        insteadOf: null,
      },
    ]);
    expect(status.local[0]?.models).toEqual(['ollama/qwen4:8b']);
    expect(status.local.map((s) => s.needsKey)).toEqual([undefined, true]);
    expect(() =>
      parseStatus({ version: '1', clis: { claude: { ...claude, billing: 'free' }, codex } }),
    ).toThrow(/clis.claude.billing/);
  });

  it('refuses a status without either, or with a sign-in that is neither yes, no nor unknown', () => {
    expect(() => parseStatus({ version: '0.1.0', clis: { claude } })).toThrow(/clis.codex/);
    expect(() =>
      parseStatus({ version: '0.1.0', clis: { claude: { ...claude, signed_in: 'x' }, codex } }),
    ).toThrow(/clis.claude.signed_in/);
  });
});

describe('parseCatalog', () => {
  const entry = {
    id: 'simpleqa_verified',
    title: 'SimpleQA Verified',
    description: 'Facts',
    source: 'https://example.com',
    tasks: 1000,
    kind: 'question',
    needs: ['web'],
    tags: [],
    licenses: ['MIT'],
    cant_run: null,
    published_grader: null,
    note: null,
  };

  it('reads entries', () => {
    expect(parseCatalog([entry])[0]?.cantRun).toBeNull();
    expect(parseCatalog([{ ...entry, cant_run: 'Needs Docker' }])[0]?.cantRun).toBe('Needs Docker');
  });

  const score = {
    who: 'GPT-5',
    score: 0.509,
    setup: 'no tools, 1,000 questions',
    source: 'https://arxiv.org/html/2509.07968v2',
    read_on: '2026-12-20',
    also: 'F1 52.3, which the paper ranks by',
  };

  it('reads published scores and their note', () => {
    const [e] = parseCatalog([
      { ...entry, published: [score, { ...score, also: null }], published_note: 'Careful.' },
    ]);
    expect(e?.published).toEqual([
      {
        who: 'GPT-5',
        score: 0.509,
        setup: 'no tools, 1,000 questions',
        source: 'https://arxiv.org/html/2509.07968v2',
        readOn: '2026-12-20',
        also: 'F1 52.3, which the paper ranks by',
      },
      expect.objectContaining({ also: null }),
    ]);
    expect(e?.publishedNote).toBe('Careful.');
  });

  it('takes an engine without published scores as having none', () => {
    const [e] = parseCatalog([entry]);
    expect(e?.published).toEqual([]);
    expect(e?.publishedNote).toBeNull();
    expect(e?.couldLookAdversarial).toBeNull();
    const [flagged] = parseCatalog([{ ...entry, could_look_adversarial: 'It has bait.' }]);
    expect(flagged?.couldLookAdversarial).toBe('It has bait.');
    expect(e?.publishedUserModel).toBeNull();
  });

  it('reads the customer model the published results used', () => {
    const [e] = parseCatalog([{ ...entry, published_user_model: 'openai/gpt-4.1-2025-04-14' }]);
    expect(e?.publishedUserModel).toBe('openai/gpt-4.1-2025-04-14');
    expect(e?.customerHasTools).toBeUndefined();
    const [tools] = parseCatalog([{ ...entry, customer_has_tools: true }]);
    expect(tools?.customerHasTools).toBe(true);
  });

  it.each([
    ['a score over 1', { score: 1.2 }],
    ['a negative score', { score: -0.1 }],
    ['a score as text', { score: '51%' }],
    ['an http source', { source: 'http://arxiv.org/x' }],
    ['a javascript source', { source: 'javascript:alert(1)' }],
    ['a file source', { source: 'file:///etc/passwd' }],
    ['a source with a password', { source: 'https://user:pw@example.com/' }],
    ['a source past 2048 characters', { source: `https://example.com/${'a'.repeat(2048)}` }],
    ['who past 80 characters', { who: 'x'.repeat(81) }],
    ['an empty who', { who: '' }],
    ['setup past 80 characters', { setup: 'x'.repeat(81) }],
    ['also past 60 characters', { also: 'x'.repeat(61) }],
    ['a read_on that is not a date', { read_on: 'yesterday' }],
    ['a read_on that is no real day', { read_on: '2026-02-30' }],
    ['a missing who', { who: undefined }],
  ])('refuses a published score with %s', (_why, change) => {
    expect(() => parseCatalog([{ ...entry, published: [{ ...score, ...change }] }])).toThrow(
      /catalog\[0\]\.published\[0\]/,
    );
  });

  it('refuses a published note past 300 characters, and more than 100 scores', () => {
    expect(() => parseCatalog([{ ...entry, published_note: 'x'.repeat(301) }])).toThrow(
      /published_note/,
    );
    expect(() =>
      parseCatalog([{ ...entry, published: Array.from({ length: 101 }, () => score) }]),
    ).toThrow(/published/);
    expect(() => parseCatalog([{ ...entry, published: 'many' }])).toThrow(/published/);
  });

  it('refuses a catalog that is not a list', () => {
    expect(() => parseCatalog({ entries: [] })).toThrow(ShapeError);
    expect(() => parseCatalog([{ ...entry, tasks: 'many' }])).toThrow(/catalog\[0\].tasks/);
  });
});

describe('parseFind', () => {
  it('reads listed, new, out of reach and problems', () => {
    const f = parseFind({
      listed: [{ name: 'a', type: 'langgraph', about: null, model: null }],
      new: [{ name: 'b', type: 'claude-code', about: 'y' }],
      out_of_reach: [{ file: 'f.py', line: 3, why: 'in a class' }],
      problems: ['p'],
      skipped: ['icloud'],
    });
    expect(f.skipped).toEqual(['icloud']);
    expect(f.found[0]?.name).toBe('b');
    expect(f.listed[0]?.about).toBeNull();
    expect(f.outOfReach[0]?.line).toBe(3);
  });

  it('reads where each agent is, which an older engine does not say', () => {
    const worktree = { folder: 'shop-fix', of: 'shop' };
    const agent = { name: 'a', type: 'langgraph', about: null };
    const where = { file: 'shop-fix/tests/a.py', example: true, worktree, id: 'ab' };
    const { found } = parseFind({ listed: [], new: [{ ...agent, ...where }, agent] });
    expect(found[0]).toMatchObject(where);
    expect(found[1]).toMatchObject({ file: null, example: false, worktree: null });
    const bad = { ...agent, worktree: { folder: 'shop-fix' } };
    expect(() => parseFind({ listed: [], new: [bad] })).toThrow(ShapeError);
  });

  it('reads what removing a saved agent would lose', () => {
    const agent = { name: 'a', type: 'langgraph', about: null };
    const listed = [
      { ...agent, by_hand: ['about'] },
      { ...agent, by_hand: null },
    ];
    expect(parseFind({ listed, new: [] }).listed.map((a) => a.byHand)).toEqual([['about'], null]);
    const bad = { ...agent, by_hand: 'about' };
    expect(() => parseFind({ listed: [bad], new: [] })).toThrow(ShapeError);
  });

  it('reads all of what a saved command or address runs', () => {
    const agent = { name: 'a', type: 'command', about: 'Mine.' };
    const listed = [{ ...agent, runs: 'node bot.js' }, { ...agent, runs: null }, agent];
    const { listed: read } = parseFind({ listed, new: [] });
    expect(read.map((a) => a.runs)).toEqual(['node bot.js', undefined, undefined]);
    expect(() => parseFind({ listed: [{ ...agent, runs: ['node'] }], new: [] })).toThrow(
      ShapeError,
    );
  });

  it("reads which key an agent's model needs and lacks", () => {
    const agent = { name: 'a', type: 'langgraph', about: null, model: null };
    const missing_key = { provider: 'OpenAI', variable: 'OPENAI_API_KEY', model: 'gpt-4.1' };
    const listed = [
      { ...agent, missing_key },
      { ...agent, missing_key: null },
      {
        ...agent,
        type: 'http',
        missing_key: { provider: null, variable: 'BOT_ENTRY', model: null },
      },
    ];
    const found = parseFind({ listed, new: [] }).listed;
    expect(found.map((a) => a.missingKey)).toEqual([
      missing_key,
      undefined,
      { provider: null, variable: 'BOT_ENTRY', model: null },
    ]);
  });

  it('refuses the wrong shape', () => {
    expect(() => parseFind({ listed: 'research' })).toThrow(ShapeError);
    expect(() => parseFind({ listed: [], new: [], skipped: 'icloud' })).toThrow(ShapeError);
    expect(() => parseFind({ listed: [], new: [], skipped: null })).toThrow(ShapeError);
    expect(parseFind({ listed: [], new: [] }).skipped).toEqual([]);
  });

  it('reads how to add an agent, which an older engine does not say', () => {
    const help = { prompt: 'Find it.', example: 'agents: []' };
    expect(parseFind({ listed: [], new: [], help }).help).toEqual(help);
    expect(parseFind({ listed: [], new: [] }).help).toBeNull();
    // The app copies no more than this.
    const long = { ...help, prompt: 'x'.repeat(10_001) };
    expect(() => parseFind({ listed: [], new: [], help: long })).toThrow(ShapeError);
  });
});

describe('parsePropose', () => {
  const said = {
    id: 'ab'.repeat(32),
    reason: 'It answers.',
    agents: [
      {
        ...{ name: 'support', type: 'python', about: null, model: null },
        ...{ file: null, example: false, worktree: null, id: null, byHand: [] },
      },
    ],
    addition: 'agents: []\n',
    file: { path: 'gg_eval_agent.py', text: 'x = 1\n' },
    left_out: true,
  };

  it('reads a proposal, and that there is no agent', () => {
    const { left_out, ...same } = said;
    expect(parsePropose(said)).toEqual({ ...same, leftOut: left_out });
    const none = parsePropose({ ...said, id: null, agents: [], file: null, addition: '' });
    expect([none.id, none.file]).toEqual([null, null]);
  });

  it('refuses the wrong shape', () => {
    for (const wrong of [
      { file: { path: 'a.py' } },
      { file: { path: 'a.py', text: 'x'.repeat(20_002) } },
      { file: 'a.py' },
      { reason: '' },
      { left_out: 'no' },
      { agents: null },
    ])
      expect(() => parsePropose({ ...said, ...wrong })).toThrow(ShapeError);
  });
});

describe('parseSuggest', () => {
  it('reads suggestions', () => {
    const s = parseSuggest({
      profile: 'Answers questions.',
      model: 'claude',
      read: ['a.py'],
      suggestions: [
        { eval: 'simpleqa_verified', title: 'SimpleQA', reason: 'facts', cant_run: null },
      ],
    });
    expect(s.suggestions[0]?.evalId).toBe('simpleqa_verified');
  });
});

describe('parseShow', () => {
  const t = (text: string, cut = false) => ({ text, cut });
  const task = {
    id: '7',
    epoch: 1,
    outcome: 'correct',
    left_out: false,
    input: t('What is 1 plus 1?'),
    answer: t('2'),
    target: t('2'),
    score: { value: t('C'), answer: t('2'), explanation: null, grader_reply: t('A') },
    error: null,
    tokens: { 'gg-login/claude-sonnet-5-5': 15 },
    steps: [
      { role: 'user', text: t('What is 1 plus 1?') },
      {
        role: 'assistant',
        text: t('Adding.'),
        tool_calls: [{ name: 'calculate', arguments: t('{"x": 1}') }],
      },
      { role: 'tool', text: t('2'), tool: 'calculate', error: null },
      { role: 'customer', text: t('Thanks.') },
    ],
    steps_cut: false,
    steps_recorded: true,
    steps_not_kept: true,
  };
  const doc = {
    log: '/r/.gg-eval/logs/a.eval',
    eval: 'simpleqa_verified',
    agent: 'bot',
    tasks: [task],
  };

  it('reads why a task failed, which an older engine leaves out', () => {
    const failure = { reason: 'It stopped.', help: null };
    const [failed, old] = parseShow({ ...doc, tasks: [{ ...task, failure }, task] }).tasks;
    expect([failed?.failure, old?.failure]).toEqual([failure, undefined]);
  });

  it("reads each task's texts, grade and steps", () => {
    const run = parseShow(doc);
    expect(run.evalId).toBe('simpleqa_verified');
    const [one] = run.tasks;
    expect(one).toMatchObject({ id: '7', epoch: 1, outcome: 'correct', leftOut: false });
    expect(one?.tokens).toEqual([{ who: 'gg-login/claude-sonnet-5-5', total: 15 }]);
    expect(one?.steps.map((s) => [s.role, s.toolCalls.length, s.tool])).toEqual([
      ['user', 0, null],
      ['assistant', 1, null],
      ['tool', 0, 'calculate'],
      ['customer', 0, null],
    ]);
    expect(one?.stepsRecorded).toBe(true);
    expect(one?.stepsNotKept).toBe(true);
    expect(one?.score).toEqual({
      value: t('C'),
      answer: t('2'),
      explanation: null,
      graderReply: t('A'),
    });
  });

  it('takes a task left out with only its id and outcome', () => {
    const left = { id: '8', epoch: 1, outcome: 'incorrect', left_out: true };
    expect(parseShow({ ...doc, tasks: [left] }).tasks[0]).toMatchObject({
      id: '8',
      leftOut: true,
      steps: [],
      input: null,
    });
    const asked = { ...left, input: { text: 'What is 2 plus 2?', cut: false } };
    expect(parseShow({ ...doc, tasks: [asked] }).tasks[0]).toMatchObject({
      leftOut: true,
      input: { text: 'What is 2 plus 2?', cut: false },
    });
  });

  it('refuses what the engine never gives', () => {
    const bad = (change: object) => () => parseShow({ ...doc, tasks: [{ ...task, ...change }] });
    expect(bad({ input: t('x'.repeat(20_001)) })).toThrow(ShapeError);
    expect(bad({ input: 'plain text' })).toThrow(ShapeError);
    expect(bad({ steps: [{ role: 'grader', text: null }] })).toThrow(ShapeError);
    expect(bad({ steps: Array(501).fill({ role: 'user', text: null }) })).toThrow(ShapeError);
    expect(bad({ outcome: 'great' })).toThrow(ShapeError);
    expect(bad({ tokens: { x: -1 } })).toThrow(ShapeError);
    expect(bad({ left_out: 'no' })).toThrow(ShapeError);
    expect(bad({ steps_recorded: 'yes' })).toThrow(ShapeError);
    expect(bad({ steps_not_kept: 1 })).toThrow(ShapeError);
    const models = Object.fromEntries(Array.from({ length: 21 }, (_, n) => [`m${String(n)}`, 1]));
    expect(bad({ tokens: models })).toThrow(ShapeError);
    expect(bad({ tokens: { ['m'.repeat(201)]: 1 } })).toThrow(ShapeError);
  });
});

describe("what a run's log recorded", () => {
  it('reads the agent, the versions and the model, or null from an engine that gives none', () => {
    const recorded = parseRun({
      ...run,
      agent_type: 'claude-code',
      agent_model: 'claude-sonnet-5-5',
      eval_version: '1-A',
      gg_eval_version: '0.1.0',
    });
    expect([
      recorded.agentType,
      recorded.agentModel,
      recorded.evalVersion,
      recorded.ggEvalVersion,
    ]).toEqual(['claude-code', 'claude-sonnet-5-5', '1-A', '0.1.0']);
    const older = parseRun(run);
    expect([older.agentType, older.agentModel, older.evalVersion, older.ggEvalVersion]).toEqual([
      null,
      null,
      null,
      null,
    ]);
    expect(() => parseRun({ ...run, agent_type: 7 })).toThrow(ShapeError);
  });

  it('reads the models the agent called and how long the run took, absent when not known', () => {
    const known = parseRun({ ...run, agent_models: ['gpt-4.1'], seconds: 113 });
    expect([known.agentModels, known.seconds]).toEqual([['gpt-4.1'], 113]);
    const unknown = parseRun({ ...run, agent_models: null, seconds: null });
    for (const name of ['agentModels', 'seconds']) {
      expect(unknown).not.toHaveProperty(name);
      expect(parseRun(run)).not.toHaveProperty(name);
    }
    for (const wrong of [{ agent_models: 'gpt-4.1' }, { seconds: -1 }, { seconds: '113' }])
      expect(() => parseRun({ ...run, ...wrong })).toThrow(ShapeError);
  });

  it('reads what the agent ran on and who paid, or null from an engine that gives neither', () => {
    const paid = parseRun({
      ...run,
      agent_on: 'api-key',
      paid_by: { agent: 'api_key', grader: 'local' },
    });
    expect([paid.agentOn, paid.paidBy]).toEqual([
      'api-key',
      { agent: 'api_key', grader: 'local', customer: null },
    ]);
    const older = parseRun(run);
    expect([older.agentOn, older.paidBy]).toEqual([
      null,
      { agent: null, grader: null, customer: null },
    ]);
    expect([parseRun({ ...run, run_on: 'local' }).runOn, older.runOn]).toEqual(['local', null]);
    expect(() => parseRun({ ...run, run_on: 'x' })).toThrow(ShapeError);
    expect(() => parseRun({ ...run, agent_on: 'x' })).toThrow(ShapeError);
    expect(() => parseRun({ ...run, paid_by: { agent: 'x' } })).toThrow(ShapeError);
  });
});

describe('what was found, and trying it', () => {
  const agent = { name: 'bot', type: 'langgraph', about: null };
  const found = (more: object) =>
    parseFind({ listed: [], new: [{ ...agent, ...more }], out_of_reach: [], problems: [] }).found;

  it('has why the engine is not sure of an agent, and nothing for the others', () => {
    // Where it is can be all there is against one, which has no words here.
    for (const said of [
      { sure: false, why: 'It asks.' },
      { sure: false, why: null },
      { sure: true, why: null },
    ])
      expect(found(said)[0]).toMatchObject(said);
    // An older engine says nothing of it.
    expect(found({})[0]).not.toHaveProperty('sure');
    expect(() => found({ sure: 'no' })).toThrow(ShapeError);
  });

  const answered = {
    ok: true,
    answer: 'Hello.',
    cut: false,
    seconds: 1.2,
    models: ['m-1'],
    failure: null,
    details: null,
  };
  it('has the answer, or why there is none', () => {
    const { ok: _, ...rest } = answered;
    expect(parseTry(answered)).toEqual(rest);
    const failure = { reason: 'No key.', help: null };
    const failed = { ...answered, ok: false, answer: null, models: [], failure };
    expect(parseTry(failed)).toMatchObject({ answer: null, failure });
  });

  it.each([
    [{ ok: 'yes' }],
    [{ answer: null }],
    [{ seconds: -1 }],
    [{ models: 'm' }],
    [{ ok: false }],
  ])('refuses %j', (more) => {
    expect(() => parseTry({ ...answered, ...more })).toThrow(ShapeError);
  });
});
