import type { ReactNode } from 'react';
import {
  type AgentOn,
  type CatalogEntry,
  customerModelProblem,
  graderModelProblem,
  type MissingKey,
  RUN_ON,
  type RunOn,
  type Status,
} from '../shared/api';
import { graderNote, hasGrader } from './grader';
import { ModelPicker } from './ModelPicker';
import {
  agentChoices,
  agentRow,
  defaultGrader,
  firstChoice,
  type ModelRow,
  modelGroups,
  modelRow,
} from './models';

/** The rows of the Models section, for the parts the eval has. The customer's and grader's are null without one. */
export interface ModelRows {
  agent: ModelRow | null;
  grader: ModelRow | null;
  customer: ModelRow | null;
}

export interface ModelsProps {
  entry: CatalogEntry;
  agent: { type: string; model: string | null; missingKey?: MissingKey } | null;
  agentOn: AgentOn | null;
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
  onGrader: (model: string) => void;
  onCustomer: (model: string) => void;
  /** Opens the screen that connects a model. */
  onConnect: () => void;
}

export function modelRows(
  o: Pick<
    ModelsProps,
    | 'entry'
    | 'agent'
    | 'agentOn'
    | 'grader'
    | 'graderChosen'
    | 'customer'
    | 'customerChosen'
    | 'runOn'
    | 'status'
  >,
): ModelRows {
  return {
    agent: o.agent && agentRow(o.agent, o.agentOn, o.status, o.runOn),
    grader: hasGrader(o.entry)
      ? modelRow('grader', o.grader, o.status, o.graderChosen, o.runOn)
      : null,
    customer:
      o.entry.publishedUserModel === null
        ? null
        : modelRow('customer', o.customer, o.status, o.customerChosen, o.runOn),
  };
}

/** Which model does each part of the run and who pays for it, with a way to change those that gg-eval chooses. */
export function ModelsSection(props: ModelsProps) {
  const { entry, status, runOn } = props;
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
    const first = row.problem ? firstChoice(role, published, status, runOn) : null;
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
  return (
    <section className="models" aria-label="Models">
      <h2 className="models-title">Models</h2>
      {adversarial !== null && <RunsOn reason={adversarial} on={runOn} onPick={props.onRunOn} />}
      {shown && rows.agent && (
        <Row
          label="Agent"
          row={rows.agent}
          offer={
            status && rows.agent.problem && runOn !== 'local'
              ? {
                  ...connect,
                  say:
                    props.agentOn === 'api-key' && status.clis.claude.found
                      ? 'Add a key'
                      : 'Set up Claude Code',
                }
              : null
          }
          warning={props.agent?.missingKey && missingKeyText(props.agent.missingKey)}
          note={
            props.agent?.type === 'claude-code' ? null : runOn === null ? (
              props.agent?.missingKey ? null : (
                'The account or key it uses there pays.'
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
          {status && props.agent?.type === 'claude-code' && (
            <ModelPicker
              name="agent's payment"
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
          )}
        </Row>
      )}
      {shown && rows.grader && (
        <Row
          label="Grader"
          row={rows.grader}
          note={note}
          offer={offer('grader', entry.publishedGrader, props.onGrader)}
        >
          {status && (
            <ModelPicker
              name="grader"
              groups={modelGroups('grader', entry.publishedGrader, status, runOn)}
              selected={props.grader || (runOn === null ? (defaultGrader(status) ?? '') : '')}
              onPick={props.onGrader}
              check={graderModelProblem}
            />
          )}
        </Row>
      )}
      {shown && rows.customer && (
        <Row
          label="Customer"
          row={rows.customer}
          offer={offer('customer', entry.publishedUserModel, props.onCustomer)}
        >
          {status && (
            <ModelPicker
              name="customer"
              groups={modelGroups('customer', entry.publishedUserModel, status, runOn)}
              selected={props.customer}
              onPick={props.onCustomer}
              check={customerModelProblem}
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
        <strong>This eval could look adversarial.</strong> {reason} So it never runs on a Claude or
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

export const missingKeyText = ({ provider, variable }: MissingKey): string =>
  `Its code uses ${provider}, but ${variable} isn't set in your environment or its .env. Unless your code gets the key some other way, every task will fail. A key added in this app isn't given to your agent.`;

function Row({
  label,
  row,
  note = null,
  warning,
  offer = null,
  children,
}: {
  label: string;
  row: ModelRow;
  note?: ReactNode;
  /** What is likely to go wrong, though the run can start. */
  warning?: string;
  /** What to do about a problem, in one click. */
  offer?: { say: string; about?: string; onPick: () => void } | null;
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
        {offer && (
          <p className="model-offer">
            <button type="button" className="text-button" onClick={offer.onPick}>
              {offer.say}
            </button>
            {offer.about && <span className="model-pays">{offer.about}</span>}
          </p>
        )}
      </div>
      {children}
    </div>
  );
}
