"""Test the guided-workflow prompts as an MCP client sees them."""
import sys
sys.path.insert(0, 'src')
import asyncio

import pytest
from fastmcp import Client

from mcp_cost_optim_genai.server import mcp

PROMPTS = {
    "quick_cost_scan": "Run a quick cost optimization scan:",
    "comprehensive_analysis": "Perform comprehensive GenAI cost analysis:",
    "bedrock_only_analysis": "Analyze Bedrock usage patterns:",
    "agentcore_only_analysis": "Analyze AgentCore Runtime configurations:",
    "analyze_with_current_models": "Analyze Bedrock usage with current model information:",
}


def _list_prompts():
    async def run():
        async with Client(mcp) as client:
            return {prompt.name: prompt for prompt in await client.list_prompts()}

    return asyncio.run(run())


def _get_text(name, arguments=None):
    async def run():
        async with Client(mcp) as client:
            return await client.get_prompt(name, arguments)

    messages = asyncio.run(run()).messages
    assert [message.role for message in messages] == ["user"]
    return messages[0].content.text


def test_all_prompts_are_covered():
    assert set(_list_prompts()) == set(PROMPTS)


@pytest.mark.parametrize("name", PROMPTS)
def test_prompt_has_optional_path_argument(name):
    arguments = _list_prompts()[name].arguments
    assert [(arg.name, bool(arg.required)) for arg in arguments] == [("path", False)]
    assert arguments[0].description


@pytest.mark.parametrize("name", PROMPTS)
def test_prompt_without_path_is_plain_text(name):
    text = _get_text(name)
    assert text.startswith(PROMPTS[name])
    assert "scan_project() on the current directory" in text


@pytest.mark.parametrize("name", PROMPTS)
def test_prompt_uses_path(name):
    text = _get_text(name, {"path": "/work/my project"})
    assert text.startswith(PROMPTS[name])
    assert "scan_project() on `/work/my project`" in text
    assert "current directory" not in text
