"""Public provider boundaries, using only dummy credentials."""
import pytest

from backend.app.core.config import Settings, settings_context
from backend.app.core.public import public_payload
from backend.app.providers.client import DecisionClient, RetrievalClient, VisionClient


@pytest.mark.parametrize("field", ["url", "key"])
def test_partial_overrides_cannot_mix_provider_credentials(field):
    settings = Settings(
        api_url="https://chat.example.test",
        api_key="chat-only",
        **{f"{role}_api_{field}": "https://other.example.test" if field == "url" else "other-only"
           for role in ("vision", "retrieval", "decision")},
    )
    with settings_context(settings):
        for client in (VisionClient(), RetrievalClient(), DecisionClient()):
            endpoint = client.endpoint if isinstance(client, DecisionClient) else client.base_url
            assert "chat.example.test" not in endpoint
            assert client.api_key != "chat-only"
            assert not (endpoint and client.api_key)
    assert "chat-only" not in repr(settings)


def test_nested_provider_config_stays_private_without_redacting_scientific_text():
    text = "The paper compares two embedding models."
    assert public_payload({"answer": text, "events": [{
        "DECISION_API_KEY": "private", "Vision_Api_Url": "private",
        "DEEP_CHAT_MODEL": "private", "provider_endpoint": "private", "Model": "private",
    }]}) == {"answer": text, "events": [{}]}
