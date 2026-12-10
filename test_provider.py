"""Minimal test for Bedrock Mantle Provider.

CAUTION: This proxy is shared with Hermes. Use minimal requests.
"""
import asyncio
import sys
sys.path.insert(0, "/mnt/data/projects/personal-agent")

from app.providers.bedrock_mantle import BedrockMantleProvider


async def test_minimal():
    """Minimal test - single short request."""
    async with BedrockMantleProvider() as provider:
        # Just say hi with minimal tokens
        response = await provider.simple_chat(
            prompt="Say 'OK'",
            model="deepseek.v3.1",
            max_tokens=10,
        )
        print("Response:", response)
        return response


if __name__ == "__main__":
    print("Testing provider (minimal, safe request)...")
    result = asyncio.run(test_minimal())
    print("Done:", result[:50] if result else "None")
