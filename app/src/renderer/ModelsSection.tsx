import type { ReactNode } from 'react';
import {
  type AgentOn,
  type CatalogEntry,
  customerModelProblem,
  graderModelProblem,
  type Status,
} from '../shared/api';
import { graderNote, hasGrader } from './grader';
import { ModelPicker } from './ModelPicker';
import {
  agentChoices,
  agentRow,
  defaultGrader,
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
  agent: { type: string; model: string | null } | null;
  agentOn: AgentOn | null;
  /** Empty for the engine's own choice. */
  grader: string;
  customer: string;
  /** Whether the person chose the customer's model, and didn't just keep the published one. */
  customerChosen: boolean;
  status: Status | null;
  onAgentOn: (on: AgentOn) => void;
  onGrader: (model: string) => void;
  onCustomer: (model: string) => void;
}

export function modelRows(
  o: Pick<
    ModelsProps,
    'entry' | 'agent' | 'agentOn' | 'grader' | 'customer' | 'customerChosen' | 'status'
  >,
): ModelRows {
  return {
    agent: o.agent && agentRow(o.agent, o.agentOn, o.status),
    grader: hasGrader(o.entry) ? modelRow('grader', o.grader, o.status) : null,
    customer:
      o.entry.publishedUserModel === null
        ? null
        : modelRow('customer', o.customer, o.status, o.customerChosen),
  };
}

/** Which model does each part of the run and who pays for it, with a way to change those that gg-eval chooses. */
export function ModelsSection(props: ModelsProps) {
  const { entry, status } = props;
  const rows = modelRows(props);
  const note = rows.grader && graderNote(props.grader || null, entry.publishedGrader);
  return (
    <section className="models" aria-label="Models">
      <h2 className="models-title">Models</h2>
      {rows.agent && (
        <Row
          label="Agent"
          row={rows.agent}
          note={
            props.agent?.type === 'claude-code' ? null : 'The account or key it uses there pays.'
          }
        >
          {status && props.agent?.type === 'claude-code' && (
            <ModelPicker
              name="agent's payment"
              groups={[
                { title: 'What the agent runs on', choices: agentChoices(status), empty: null },
              ]}
              selected={props.agentOn ?? 'sign-in'}
              onPick={(on) => {
                props.onAgentOn(on as AgentOn);
              }}
            />
          )}
        </Row>
      )}
      {rows.grader && (
        <Row label="Grader" row={rows.grader} note={note}>
          {status && (
            <ModelPicker
              name="grader"
              groups={modelGroups('grader', entry.publishedGrader, status)}
              selected={props.grader || (defaultGrader(status) ?? '')}
              onPick={props.onGrader}
              check={graderModelProblem}
            />
          )}
        </Row>
      )}
      {rows.customer && (
        <Row label="Customer" row={rows.customer}>
          {status && (
            <ModelPicker
              name="customer"
              groups={modelGroups('customer', entry.publishedUserModel, status)}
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

function Row({
  label,
  row,
  note = null,
  children,
}: {
  label: string;
  row: ModelRow;
  note?: string | null;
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
        {row.problem && <p className="model-problem">{row.problem}</p>}
        {row.note && <p className="model-note">{row.note}</p>}
        {!row.problem && !row.note && note && <p className="model-note">{note}</p>}
      </div>
      {children}
    </div>
  );
}
