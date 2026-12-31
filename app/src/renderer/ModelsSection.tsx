import { type ReactNode, useEffect, useRef, useState } from 'react';
import {
  type AgentOn,
  agentModelProblem,
  type CatalogEntry,
  CLAUDE_NAMES,
  customerModelProblem,
  graderModelProblem,
  type MissingKey,
  RUN_ON,
  type RunOn,
  type Status,
} from '../shared/api';
import { canChangeModel, otherModelRow } from './agent-model';
import { graderNote, hasGrader } from './grader';
import { type Listed, listLooks, listsFrom } from './list-looks';
import { ModelPicker } from './ModelPicker';
import {
  agentChoices,
  agentModels,
  agentRow,
  customerRole,
  defaultGrader,
  firstChoice,
  listsNote,
  type ModelRow,
  modelGroups,
  modelRow,
} from './models';
import { customerHelp, customerNote } from './needs';
import { AgentModelPicker } from './OtherModel';
import { api, failed, Whole } from './ui';

/** The rows of the Models section, for the parts the eval has. The customer's and grader's are null without one. */
export interface ModelRows {
  agent: ModelRow | null;
  grader: ModelRow | null;
  customer: ModelRow | null;
}

export interface ModelsProps {
  /** The folder that is open, whose own CLIs aren't asked for their models. */
  repo?: string | null;
  entry: CatalogEntry;
  agent: { type: string; model: string | null; missingKey?: MissingKey } | null;
  agentOn: AgentOn | null;
  /**
   * What the person chose for a Claude Code agent that names no model, or the model that another agent is put on in place
   * of the one in its own code. Null for the engine's own choice, and the agent's.
   */
  agentModel?: string | null;
  /** Empty for the engine's own choice. */
  grader: string;
  customer: string;
  /** Whether the person chose the grader, and it isn't just the published one that such an eval has first. */
  graderChosen: boolean;
  /** Whether the person chose the customer's model, and didn't just keep the published one. */
  customerChosen: boolean;
  /** What the person chose for an eval that could look adversarial, or null for none yet, or for another eval. */
  runOn: RunOn | null;
  /** Whether they said what the agent, which chooses its own model, uses. */
  agentChecked: boolean;
  status: Status | null;
  onRunOn: (on: RunOn) => void;
  onAgentChecked: (yes: boolean) => void;
  onAgentOn: (on: AgentOn) => void;
  onAgentModel?: (model: string) => void;
  onGrader: (model: string) => void;
  onCustomer: (model: string) => void;
  /** Opens the screen that connects a model. */
  onConnect: () => void;
  /** Takes the eval away, to choose another. */
  onAnother?: () => void;
}

export function modelRows(
  o: Pick<
    ModelsProps,
    | 'entry'
    | 'agent'
    | 'agentOn'
    | 'agentModel'
    | 'grader'
    | 'graderChosen'
    | 'customer'
    | 'customerChosen'
    | 'runOn'
    | 'status'
  >,
): ModelRows {
  return {
    agent:
      o.agentModel && o.agent?.type !== 'claude-code'
        ? otherModelRow(o.agentModel, o.status, o.runOn)
        : o.agent && agentRow(o.agent, o.agentOn, o.status, o.runOn, o.agentModel),
    grader: hasGrader(o.entry)
      ? modelRow('grader', o.grader, o.status, o.graderChosen, o.runOn)
      : null,
    customer:
      o.entry.publishedUserModel === null
        ? null
        : modelRow(customerRole(o.entry), o.customer, o.status, o.customerChosen, o.runOn),
  };
}

/** Which model does each part of the run and who pays for it, with a way to change those that gg-eval chooses. */
export function ModelsSection(props: ModelsProps) {
  const { entry, status, runOn, repo = null } = props;
  const [{ lists, asking }, setListed] = useState<Listed>({ lists: null, asking: false });
  const repoNow = useRef(repo);
  repoNow.current = repo;
  const [looks] = useState(() =>
    listLooks(() => api.models(repoNow.current).catch(failed), setListed),
  );
  const keys = listsFrom(repo, status);
  useEffect(() => {
    if (keys !== null) looks.keysAre(keys);
  }, [looks, keys]);
  const now = lists?.ok ? lists.value : null;
  // Each time a picker opens. The main process keeps the answer for a while.
  const listed = { onOpen: looks.look, note: status && listsNote(lists, asking && !now, status) };
  const claude = props.agent?.type === 'claude-code' ? props.agent : null;
  const adversarial = entry.couldLookAdversarial;
  const rows = modelRows(props);
  // What each can be depends on the choice, so that comes first.
  const shown = adversarial === null || runOn !== null;
  const connect = { say: 'Connect a model', onPick: props.onConnect };
  /** What gets a role a model in one click: one that is connected, or else connecting one. */
  const offer = (
    role: 'grader' | 'customer',
    published: string | null,
    pick: (m: string) => void,
  ) => {
    const row = rows[role];
    if (!status || (!row?.problem && !row?.note)) return null;
    const as = role === 'customer' ? customerRole(entry) : role;
    const first = row.problem ? firstChoice(as, published, status, runOn) : null;
    if (!first) return connect;
    return {
      say: `Use ${first.name}`,
      about: first.about,
      onPick: () => {
        pick(first.value);
      },
    };
  };
  const note = rows.grader && graderNote(props.grader || null, entry.publishedGrader);
  const played = rows.customer && customerNote(props.customer, entry.publishedUserModel);
  const customerOffer = offer('customer', entry.publishedUserModel, props.onCustomer);
  return (
    <section className="models" aria-label="Models">
      <h2 className="models-title">Models</h2>
      {adversarial !== null && <RunsOn reason={adversarial} on={runOn} onPick={props.onRunOn} />}
      {shown && rows.agent && (
        <Row
          label="Agent"
          row={rows.agent}
          offer={
            status && rows.agent.problem && runOn !== 'local' && !props.agentModel
              ? {
                  ...connect,
                  say:
                    props.agentOn === 'api-key' && status.clis.claude.found
                      ? 'Add a key'
                      : 'Set up Claude Code',
                }
              : null
          }
          warning={
            // On another model, it needs no key for its own.
            props.agentModel || !props.agent?.missingKey
              ? undefined
              : missingKeyText(props.agent.missingKey, status)
          }
          note={
            claude ? (
              claude.model !== null && 'Set in gg-eval.yaml. Remove it there to choose here.'
            ) : runOn === null ? (
              props.agentModel ? (
                'Not its own model.'
              ) : props.agent?.missingKey ? null : (
                'Paid for by its own account or key.'
              )
            ) : (
              <label className="model-confirm">
                <input
                  type="checkbox"
                  checked={props.agentChecked}
                  onChange={(e) => {
                    props.onAgentChecked(e.target.checked);
                  }}
                />
                {runOn === 'local'
                  ? "It uses only models on this computer, and no Claude or ChatGPT subscription. gg-eval can't check."
                  : "It doesn't use a Claude or ChatGPT subscription. gg-eval can't check."}
              </label>
            )
          }
        >
          {status && claude && (
            <div className="model-pickers">
              {claude.model === null && props.onAgentModel && (
                <ModelPicker
                  onConnect={props.onConnect}
                  name="agent's model"
                  say="Model"
                  groups={[{ title: 'Claude Code', choices: agentModels(now), empty: null }]}
                  selected={props.agentModel ?? CLAUDE_NAMES[0]}
                  onPick={props.onAgentModel}
                  check={agentModelProblem}
                  example="MODEL"
                  {...listed}
                />
              )}
              <ModelPicker
                onConnect={props.onConnect}
                name="agent's payment"
                say={claude.model === null ? 'Payment' : 'Change'}
                groups={[
                  {
                    title: 'What the agent runs on',
                    choices: agentChoices(status, runOn),
                    empty: null,
                  },
                ]}
                selected={props.agentOn ?? 'sign-in'}
                onPick={(on) => {
                  props.onAgentOn(on as AgentOn);
                }}
              />
            </div>
          )}
          {status &&
            props.agent &&
            !claude &&
            canChangeModel(props.agent) &&
            props.onAgentModel && (
              <AgentModelPicker
                onConnect={props.onConnect}
                status={status}
                runOn={runOn}
                model={props.agentModel ?? ''}
                say={props.agent.missingKey && !props.agentModel ? 'Choose another model' : 'Model'}
                lists={now}
                {...listed}
                onPick={props.onAgentModel}
              />
            )}
        </Row>
      )}
      {shown && rows.grader && (
        <Row
          label="Grader"
          row={rows.grader}
          note={note && <Whole>{note}</Whole>}
          offer={offer('grader', entry.publishedGrader, props.onGrader)}
        >
          {status && (
            <ModelPicker
              onConnect={props.onConnect}
              name="grader"
              groups={modelGroups('grader', entry.publishedGrader, status, runOn, now)}
              selected={props.grader || (runOn === null ? (defaultGrader(status) ?? '') : '')}
              onPick={props.onGrader}
              check={graderModelProblem}
              {...listed}
            />
          )}
        </Row>
      )}
      {shown && rows.customer && (
        <Row
          label="Customer"
          row={rows.customer}
          note={played && <Whole>{played}</Whole>}
          offer={customerOffer}
          help={rows.customer.problem && status && customerHelp(entry, status, runOn)}
          more={[
            // Without a model to offer, the offer is to connect one.
            ...(customerOffer && customerOffer !== connect
              ? [{ ...connect, say: 'Add a key' }]
              : []),
            ...(props.onAnother ? [{ say: 'Choose another eval', onPick: props.onAnother }] : []),
          ]}
        >
          {status && (
            <ModelPicker
              onConnect={props.onConnect}
              name="customer"
              groups={modelGroups(
                customerRole(entry),
                entry.publishedUserModel,
                status,
                runOn,
                now,
              )}
              selected={props.customer}
              onPick={props.onCustomer}
              check={customerModelProblem}
              {...listed}
            />
          )}
        </Row>
      )}
    </section>
  );
}

/** The choice that an eval that could look adversarial needs, with the reason. */
function RunsOn({
  reason,
  on,
  onPick,
}: {
  reason: string;
  on: RunOn | null;
  onPick: (on: RunOn) => void;
}) {
  return (
    <div className="runs-on">
      <p>
        <strong>This eval could look adversarial.</strong> {reason} It never runs on a Claude or
        ChatGPT subscription.{on === 'api-key' && ' A provider can still act on an API account.'}
      </p>
      <fieldset className="segmented">
        <legend className="visually-hidden">What it runs on</legend>
        {RUN_ON.map((value) => (
          <label key={value}>
            <input
              type="radio"
              name="runs-on"
              className="visually-hidden"
              value={value}
              checked={on === value}
              onChange={() => {
                onPick(value);
              }}
            />
            {value === 'local' ? 'Run locally' : 'API key'}
          </label>
        ))}
      </fieldset>
    </div>
  );
}

/** Whether it can't run at all. Without a model's key it may, as its code can have one that gg-eval didn't find. */
export const cantRun = (agent: { missingKey?: MissingKey } | null): boolean =>
  agent?.missingKey?.provider === null;

const setIt = (variable: string): string => `set ${variable} and open gg-eval again.`;

export function missingKeyText(
  { provider, variable }: MissingKey,
  status: Status | null,
  /** For one question, which is always on the agent's own model. */
  trying = false,
): string {
  if (provider === null)
    return `This agent can't run without ${variable}. To fix that, ${setIt(variable)}`;
  const added = status?.keys.some((k) => k.variable === variable && k.set && k.from === 'app');
  if (trying)
    return `This agent needs ${provider === 'Google' ? 'a' : 'an'} ${provider} API key${added ? " of its own, as its code can't use the one you added here" : ", and gg-eval didn't find one"}. It most likely can't answer. To fix that, ${setIt(variable)}`;
  return added
    ? `This agent's own code can't use the ${provider} key you added here, so the run will most likely fail. Choose another model to run it on your key.`
    : `This agent needs ${provider === 'Google' ? 'a' : 'an'} ${provider} API key, and gg-eval didn't find one. The run will most likely fail. Choose another model, or ${setIt(variable)}`;
}

function Row({
  label,
  row,
  note = null,
  warning,
  offer = null,
  help,
  more = [],
  children,
}: {
  label: string;
  row: ModelRow;
  note?: ReactNode;
  /** What is likely to go wrong, though the run can start. */
  warning?: string;
  /** What to do about a problem, in one click. */
  offer?: { say: string; about?: string; onPick: () => void } | null;
  /** What the part is and what can be done, when there is a problem. */
  help?: string | null;
  /** What else can be done then. */
  more?: { say: string; onPick: () => void }[];
  children: ReactNode;
}) {
  return (
    <div className="model-row">
      <span className="model-part">{label}</span>
      <div className="model-said">
        <p>
          <strong>{row.name}</strong>
          {row.pays && <span className="model-pays"> on {row.pays}</span>}
        </p>
        {row.problem && (
          // Nothing is wrong when there is another model to use.
          <p className={offer?.about ? 'model-note' : 'model-problem'}>{row.problem}</p>
        )}
        {warning && <p className="model-problem">{warning}</p>}
        {row.note && <p className="model-note">{row.note}</p>}
        {!row.problem && !row.note && note && <p className="model-note">{note}</p>}
        {help && <p className="model-help">{help}</p>}
        {offer && (
          <p className="model-offer">
            <button type="button" className="text-button" onClick={offer.onPick}>
              {offer.say}
            </button>
            {offer.about && <span className="model-pays">{offer.about}</span>}
          </p>
        )}
        {help && more.length > 0 && (
          <p className="model-offer">
            {more.map((m) => (
              <button key={m.say} type="button" className="text-button" onClick={m.onPick}>
                {m.say}
              </button>
            ))}
          </p>
        )}
      </div>
      {children}
    </div>
  );
}
