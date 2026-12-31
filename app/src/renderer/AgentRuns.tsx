/** What a run starts or asks, for an agent that isn't Claude Code, and that it can cost money. */
export function AgentRuns({ agent }: { agent: { type: string; runs?: string | null } }) {
  if (agent.runs && agent.type === 'command')
    return (
      <>
        Starts <code>{agent.runs}</code> on this computer for each task. That can cost money.
      </>
    );
  if (agent.runs)
    return (
      <>
        Each question goes to <code>{agent.runs}</code>. That can cost money.
      </>
    );
  return (
    <>
      <strong>Runs its own code</strong> on this computer. Its models and tools can cost money.
    </>
  );
}
