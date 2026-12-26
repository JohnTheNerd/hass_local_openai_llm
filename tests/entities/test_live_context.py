"""Exercise the conversation request against Home Assistant's real Assist API."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import conversation
from homeassistant.components.homeassistant import llm as provider
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.const import CONF_LLM_HASS_API, CONF_PROMPT
from homeassistant.core import Context
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

from custom_components.local_openai.config_flow import ConversationFlowHandler
from custom_components.local_openai.const import (
    CONF_INLINE_LIVE_CONTEXT,
    CONF_LIVE_CONTEXT_TEMPLATE,
    CONF_PROMPT_WARMUP,
)
from custom_components.local_openai.conversation import LocalAiConversationEntity
from custom_components.local_openai.entity import AgentContext
from custom_components.local_openai.live_context import live_context_api


@pytest.fixture
async def agent(
    mock_conversation_entity: LocalAiConversationEntity,
) -> LocalAiConversationEntity:
    """Set up a synthetic home and a normal conversation agent."""
    entity = mock_conversation_entity
    entity.entity_id = "conversation.test"
    hass = entity.hass
    for domain in ("homeassistant", "conversation", "llm"):
        assert await async_setup_component(hass, domain, {})
    await hass.async_block_till_done()
    hass.states.async_set(
        "light.desk", "on", {"friendly_name": "Desk", "brightness": 128}
    )
    hass.states.async_set("sensor.private", "hidden-value")
    async_expose_entity(hass, "conversation", "light.desk", True)
    async_expose_entity(hass, "conversation", "sensor.private", False)
    entity.subentry = replace(
        entity.subentry,
        data={
            **entity.options,
            CONF_PROMPT: "Keep my instructions.",
            CONF_LLM_HASS_API: ["assist"],
            CONF_INLINE_LIVE_CONTEXT: True,
        },
    )
    return entity


async def request_args(
    agent: LocalAiConversationEntity, log: conversation.ChatLog | None = None
) -> dict[str, Any]:
    """Stop just before sending a request to the model."""
    user = conversation.ConversationInput(
        text="Is it on?",
        context=Context(),
        language="en",
        agent_id=agent.entity_id,
        conversation_id="test",
        device_id=None,
        satellite_id=None,
    )
    if log is None:
        log = conversation.ChatLog(hass=agent.hass, conversation_id="test")
    log.content.append(conversation.UserContent(content=user.text))
    with (
        patch.object(agent, "_run_agent_loop", return_value=False) as loop,
        patch.object(conversation, "async_get_result_from_chat_log"),
    ):
        await agent._async_handle_message(user, log)  # noqa: SLF001
    return loop.call_args.args[1]


async def test_settings(agent: LocalAiConversationEntity) -> None:
    """Existing agents opt in explicitly."""
    flow = ConversationFlowHandler()
    flow.hass = agent.hass
    entry = agent.entry
    entry.runtime_data.models.list = AsyncMock(return_value=MagicMock(data=[]))
    with patch.object(flow, "_get_entry", return_value=entry):
        schema = await flow.get_schema()
    markers = {str(key): key for key in schema.schema}
    assert markers[CONF_INLINE_LIVE_CONTEXT].default() is False
    assert CONF_LIVE_CONTEXT_TEMPLATE in markers


async def test_live_context(agent: LocalAiConversationEntity) -> None:
    """Follow HA's current wording, keep other tools and avoid storing the snapshot."""
    log = conversation.ChatLog(hass=agent.hass, conversation_id="test")
    with patch.object(
        provider, "DYNAMIC_CONTEXT_PROMPT", "Changed instructions for the lookup"
    ):
        args = await request_args(agent, log)
    system = args["messages"][0]["content"]
    assert "Changed instructions" not in system
    assert "Keep my instructions." in system
    assert system.count("|light|Desk|on|") == 1
    assert "brightness_pct=50" in system
    assert "hidden-value" not in system
    assert "brightness_pct" not in log.content[0].content
    assert all(
        t["function"]["name"] != provider.GetLiveContextTool.name for t in args["tools"]
    )
    assert all(
        not isinstance(t, provider.GetLiveContextTool) for t in log.llm_api.tools
    )

    agent.hass.states.async_set("light.desk", "off", {"friendly_name": "Desk"})
    args = await request_args(agent, log)
    assert "|light|Desk|off" in args["messages"][0]["content"]
    assert "brightness_pct" not in args["messages"][0]["content"]

    async_expose_entity(agent.hass, "conversation", "light.desk", False)
    args = await request_args(agent, log)
    assert "Desk" not in args["messages"][0]["content"]


async def test_toggle_and_extra_context(agent: LocalAiConversationEntity) -> None:
    """Switch on and off within one conversation, rendering extra data only on opt-in."""
    log = conversation.ChatLog(hass=agent.hass, conversation_id="test")
    for enabled in [False, True, False]:
        agent.subentry = replace(
            agent.subentry,
            data={
                **agent.options,
                CONF_INLINE_LIVE_CONTEXT: enabled,
                CONF_LIVE_CONTEXT_TEMPLATE: "Weather {{ 10 + 2 }}",
            },
        )
        args = await request_args(agent, log)
        system = args["messages"][0]["content"]
        names = {t["function"]["name"] for t in args["tools"]}
        assert ("Weather 12" in system) == enabled
        assert (provider.GetLiveContextTool.name in names) != enabled
        assert (provider.DYNAMIC_CONTEXT_PROMPT in system) != enabled
        if not enabled:
            original = names
        else:
            assert names == original - {provider.GetLiveContextTool.name}


async def test_no_assist(agent: LocalAiConversationEntity) -> None:
    """Never add home state to a conversation without Assist."""
    agent.subentry = replace(
        agent.subentry,
        data={
            **agent.options,
            CONF_LLM_HASS_API: [],
            CONF_LIVE_CONTEXT_TEMPLATE: "Extra data",
        },
    )
    args = await request_args(agent)
    system = args["messages"][0]["content"]
    assert "Desk" not in system
    assert "Extra data" not in system


async def test_incompatible_provider(agent: LocalAiConversationEntity) -> None:
    """A provider change must not leave a missing tool or duplicate instructions."""
    actual = provider.async_get_tools

    def changed(*args: Any, **kwargs: Any) -> Any:
        part = actual(*args, **kwargs)
        if part:
            part.tools.append(provider.GetLiveContextTool())
        return part

    with patch.object(provider, "async_get_tools", changed):
        args = await request_args(agent)
    assert provider.DYNAMIC_CONTEXT_PROMPT in args["messages"][0]["content"]
    assert "brightness_pct" not in args["messages"][0]["content"]
    assert any(
        t["function"]["name"] == provider.GetLiveContextTool.name for t in args["tools"]
    )


async def test_merged(agent: LocalAiConversationEntity) -> None:
    """Core builds the tool roster after filtering and preserves admin checks."""
    other = MagicMock(spec=llm.API, id="other", hass=agent.hass, requires_admin=False)
    other.async_get_api_instance = AsyncMock(
        return_value=llm.APIInstance(
            api=other, tools=[], api_prompt="Extra provider.", llm_context=MagicMock()
        )
    )
    registered = [*llm.async_get_apis(agent.hass), other]
    agent.subentry = replace(
        agent.subentry, data={**agent.options, CONF_LLM_HASS_API: ["assist", "other"]}
    )
    with patch.object(llm, "async_get_apis", return_value=registered):
        args = await request_args(agent)
        system = args["messages"][0]["content"]
        assert "Extra provider." in system
        assert provider.GetLiveContextTool.name not in system
        assert "|light|Desk|on|" in system
        other.requires_admin = True
        assert live_context_api(agent.hass, ["assist", "other"]).requires_admin


async def test_prompt_mismatch(agent: LocalAiConversationEntity) -> None:
    """Do not drop a tool if Core no longer includes its fragment verbatim."""
    original = llm.async_get_api

    async def changed(*args: Any, **kwargs: Any) -> llm.APIInstance:
        instance = await original(*args, **kwargs)
        return replace(instance, api_prompt="Rendered differently.")

    with patch.object(llm, "async_get_api", changed):
        args = await request_args(agent)
    assert "Rendered differently." in args["messages"][0]["content"]
    assert "brightness_pct" not in args["messages"][0]["content"]
    assert any(
        t["function"]["name"] == provider.GetLiveContextTool.name for t in args["tools"]
    )


async def test_template_error_and_delimiters(agent: LocalAiConversationEntity) -> None:
    """A broken optional template should not stop Assist or add fake rows."""
    agent.hass.states.async_set("light.desk", "on", {"friendly_name": "Lamp|One\nRow"})
    agent.subentry = replace(
        agent.subentry,
        data={**agent.options, CONF_LIVE_CONTEXT_TEMPLATE: "{{ 1 / 0 }}"},
    )
    args = await request_args(agent)
    assert r"|light|Lamp\|One\nRow|on" in args["messages"][0]["content"]


async def test_tool_refresh(agent: LocalAiConversationEntity) -> None:
    """A second generation should see the result of a state-changing action."""
    log = MagicMock()
    log.llm_api.llm_context.assistant = "conversation"
    log.content = []
    observed = []

    async def issue_request(**kwargs: Any) -> MagicMock:
        observed.append(kwargs["messages"][0]["content"])
        agent.hass.states.async_set("light.desk", "off", {"friendly_name": "Desk"})
        log.unresponded_tool_results = len(observed) == 1
        return MagicMock()

    async def respond(*args: Any) -> AsyncIterator[conversation.AssistantContent]:
        yield conversation.AssistantContent(agent_id=agent.entity_id, content="ok")

    log.async_add_delta_content_stream = respond
    client = agent.entry.runtime_data
    client.chat.completions.create = AsyncMock(side_effect=issue_request)
    first = (await request_args(agent))["messages"][0]["content"]
    prefix = first.split("Use this current snapshot", 1)[0]
    await agent._run_agent_loop(  # noqa: SLF001
        client,
        {"messages": [{"role": "system", "content": first}], "model": "test"},
        log,
        AgentContext(live_prefix=prefix),
    )
    assert len(observed) == 2
    assert "|light|Desk|on" in observed[0]
    assert "|light|Desk|off" in observed[1]
    assert "|light|Desk|on" not in observed[1]


@pytest.mark.parametrize("changed", [False, True])
async def test_warmup_snapshot(agent: LocalAiConversationEntity, changed: bool) -> None:
    """Reuse an identical prefix but never send stale state to preserve a hit."""
    agent.subentry = replace(
        agent.subentry,
        data={
            **agent.options,
            CONF_PROMPT_WARMUP: True,
            CONF_LIVE_CONTEXT_TEMPLATE: "Weather {{ 10 + 2 }}",
        },
    )
    client = agent.entry.runtime_data.with_options.return_value
    client.chat.completions.create = AsyncMock()
    await agent.async_prepare("en")
    warm = client.chat.completions.create.call_args.kwargs
    assert warm["max_tokens"] == 1
    assert "|light|Desk|on" in warm["messages"][0]["content"]
    assert "Weather 12" in warm["messages"][0]["content"]
    if changed:
        agent.hass.states.async_set("light.desk", "off", {"friendly_name": "Desk"})
    real = await request_args(agent)
    assert real["tools"] == warm["tools"]
    if changed:
        assert "|light|Desk|off" in real["messages"][0]["content"]
        assert "|light|Desk|on" not in real["messages"][0]["content"]
    else:
        assert real["messages"][0] == warm["messages"][0]
