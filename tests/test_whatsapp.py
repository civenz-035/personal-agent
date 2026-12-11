"""Tests for WhatsApp provider and routes."""

import pytest
from fastapi.testclient import TestClient

from app.providers.whatsapp_provider import WhatsAppProvider, get_whatsapp_provider
from app.main import app

client = TestClient(app)


class TestWhatsAppProvider:
    """Test WhatsAppProvider functionality."""
    
    def test_init_default_config(self):
        """Provider initializes with default config."""
        provider = WhatsAppProvider()
        assert provider.aws_region == "ap-southeast-1"
        assert provider.channel_id == ""
        assert provider.api_key == ""
    
    def test_init_with_config(self):
        """Provider initializes with provided config."""
        config = {
            "aws_region": "us-east-1",
            "channel_id": "test-channel",
            "api_key": "test-key"
        }
        provider = WhatsAppProvider(config)
        assert provider.aws_region == "us-east-1"
        assert provider.channel_id == "test-channel"
        assert provider.api_key == "test-key"
    
    def test_initialize_not_configured(self):
        """Initialize returns False when not fully configured."""
        provider = WhatsAppProvider()
        # Sync wrapper for async method
        import asyncio
        result = asyncio.run(provider.initialize())
        assert result is False
    
    def test_initialize_configured(self):
        """Initialize returns True when configured."""
        config = {
            "channel_id": "test-channel",
            "api_key": "test-key"
        }
        provider = WhatsAppProvider(config)
        import asyncio
        result = asyncio.run(provider.initialize())
        assert result is True
    
    def test_verify_webhook_success(self):
        """Webhook verification with correct token."""
        config = {"webhook_verify_token": "my-token"}
        provider = WhatsAppProvider(config)
        
        result = provider.verify_webhook("subscribe", "my-token", "challenge123")
        assert result == "challenge123"
    
    def test_verify_webhook_failure(self):
        """Webhook verification with wrong token."""
        config = {"webhook_verify_token": "my-token"}
        provider = WhatsAppProvider(config)
        
        result = provider.verify_webhook("subscribe", "wrong-token", "challenge123")
        assert result is None
    
    def test_extract_content_text(self):
        """Extract text content."""
        provider = WhatsAppProvider()
        msg = {"type": "text", "text": {"body": "Hello world"}}
        assert provider._extract_content(msg) == "Hello world"
    
    def test_extract_content_image(self):
        """Extract image content with caption."""
        provider = WhatsAppProvider()
        msg = {"type": "image", "image": {"caption": "My photo"}}
        assert provider._extract_content(msg) == "[Image] My photo"
    
    def test_extract_content_audio(self):
        """Extract audio content."""
        provider = WhatsAppProvider()
        msg = {"type": "audio"}
        assert provider._extract_content(msg) == "[Voice message]"
    
    def test_process_webhook_empty(self):
        """Process empty webhook payload."""
        provider = WhatsAppProvider()
        messages = provider.process_webhook_payload({})
        assert messages == []
    
    def test_process_webhook_text_message(self):
        """Process text message webhook."""
        provider = WhatsAppProvider()
        payload = {
            "events": [{
                "type": "message.received",
                "from": "+66812345678",
                "timestamp": "2024-01-15T10:30:00Z",
                "message": {
                    "id": "msg123",
                    "type": "text",
                    "text": {"body": "Hello bot"}
                }
            }]
        }
        messages = provider.process_webhook_payload(payload)
        assert len(messages) == 1
        assert messages[0]["sender_id"] == "+66812345678"
        assert messages[0]["content"] == "Hello bot"
        assert messages[0]["channel"] == "whatsapp"


class TestWhatsAppRoutes:
    """Test WhatsApp API routes."""
    
    def test_health_not_configured(self):
        """Health check when not configured."""
        response = client.get("/whatsapp/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "not_configured"
    
    def test_webhook_verify_missing_params(self):
        """Webhook verification without params."""
        response = client.get("/whatsapp/webhook")
        assert response.status_code == 403
    
    def test_webhook_verify_wrong_token(self):
        """Webhook verification with wrong token."""
        response = client.get("/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=test")
        assert response.status_code == 403


class TestWhatsAppTools:
    """Test WhatsApp tools."""
    
    def test_get_whatsapp_status_not_configured(self):
        """Status check when not configured."""
        import asyncio
        from app.tools.builtin.whatsapp_tools import get_whatsapp_status
        
        result = asyncio.run(get_whatsapp_status())
        assert result["configured"] is False
        assert result["channel_id"] is False
        assert result["api_key"] is False
    
    def test_send_whatsapp_message_not_configured(self):
        """Send message when not configured returns error."""
        import asyncio
        from app.tools.builtin.whatsapp_tools import send_whatsapp_message
        
        result = asyncio.run(send_whatsapp_message(
            phone_number="+66812345678",
            message="Test"
        ))
        assert result["success"] is False
        assert "not configured" in result["error"].lower()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
