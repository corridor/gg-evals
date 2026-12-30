"""Has the user's own Claude Code play an eval's customer, as the eval has a model play it.

Its system prompt is the eval's, and the conversation is one that Claude Code has itself, so nothing that the eval wrote
is changed. Claude Code does add to it: a line before the system prompt that says it is a Claude agent, and a message
with the system it runs on, the model's name and the date. It has no setting for a temperature.
"""

import uuid
from typing import NoReturn

from inspect_ai._util.registry import registry_info, set_registry_info
from inspect_ai.model import (
    ChatMessage,
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageUser,
    GenerateConfig,
    Model,
    ModelAPI,
    ModelOutput,
    get_model,
)
from inspect_ai.solver import TaskState
from inspect_ai.tool import ToolChoice, ToolInfo
from inspect_ai.util import store

from gg_eval.agent_model import apart, end_task
from gg_eval.claude_codex import CliError, Conversation

CUSTOMER = "gg-eval:customer"
"""Where a task's store has which conversation is its own."""
EMPTY = "(no content)"
"""What Claude is sent for a message with nothing in it, which its API refuses. Inspect sends it the same."""


class ClaudeCodeCustomer(ModelAPI):
    def __init__(self, model_name: str) -> None:
        super().__init__(model_name)
        self.talks: dict[str, Conversation] = {}
        self.said: dict[str, list[str]] = {}
        """What each customer has said."""

    async def generate(
        self, input: list[ChatMessage], tools: list[ToolInfo], tool_choice: ToolChoice, config: GenerateConfig
    ) -> ModelOutput:
        if tools:
            _fail("Claude Code can't be given an eval's tools.")
        key = store().get(CUSTOMER)
        if key is None:
            key = uuid.uuid4().hex
            store().set(CUSTOMER, key)
        said = self.said.setdefault(key, [])
        # The system prompt, what the customer hears first, and then its own words and the agent's in turn.
        system, *talk = input
        its_own, heard = talk[1::2], talk[::2]
        if (
            not isinstance(system, ChatMessageSystem)
            or not all(isinstance(message, ChatMessageUser) for message in heard)
            or not all(isinstance(message, ChatMessageAssistant) for message in its_own)
            or [message.text for message in its_own] != said
            or len(heard) != len(said) + 1
        ):
            _fail("The eval's conversation isn't the one that Claude Code had.")
        if key not in self.talks:
            self.talks[key] = Conversation(system.text, model=self.model_name)
        text = heard[-1].text
        try:
            answer = await apart(self.talks[key].say(text if text.strip() else EMPTY))
        except (CliError, OSError) as err:
            _fail(str(err))
        said.append(answer.text)
        output = ModelOutput.from_content(model=answer.ran_on or self.model_name, content=answer.text)
        output.usage = answer.usage
        return output

    async def end(self, state: TaskState) -> None:
        """Ends a task's conversation, however the task ended."""
        key = state.store.get(CUSTOMER)
        self.said.pop(key, None)
        if talk := self.talks.pop(key, None):
            await talk.end()


def _fail(why: str) -> NoReturn:
    end_task(f"The customer's model failed: {why}")


def customer_model(name: str) -> tuple[Model, ClaudeCodeCustomer]:
    """The customer as Inspect's model, under the name that Claude Code's models have there, and its API, which ends
    each task's conversation."""
    asked = get_model(name)
    api = ClaudeCodeCustomer(asked.name)
    set_registry_info(api, registry_info(asked.api))
    return Model(api, GenerateConfig()), api
