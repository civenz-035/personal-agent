/**
 * Agent Bridge
 * Connects WhatsApp Gateway to Personal-Agent via REST API
 */

import type { WhatsAppMessage, AgentResponse, GatewayConfig } from './types.js';

export class AgentBridge {
  private config: GatewayConfig;

  constructor(config: GatewayConfig) {
    this.config = config;
  }

  /**
   * Initialize connection (no-op for REST API)
   */
  connect(): void {
    console.log(`✅ Agent Bridge initialized (REST API mode)`);
    console.log(`   Agent API: ${this.config.agentApiUrl}`);
  }

  /**
   * Send message to Personal-Agent and get response via REST API
   */
  async processMessage(msg: WhatsAppMessage): Promise<AgentResponse | null> {
    const apiUrl = `${this.config.agentApiUrl}/api/channels/baileys/webhook`;

    const payload = {
      id: msg.id,
      from: msg.from,
      to: msg.to,
      text: msg.text,
      timestamp: msg.timestamp,
      type: msg.type,
      quotedMessageId: msg.quotedMessageId,
      senderName: msg.senderName,
    };

    console.log(`\n🚀 Sending to Agent: ${msg.text.substring(0, 50)}...`);

    try {
      const headers: Record<string, string> = {
        'Content-Type': 'application/json',
      };
      if (this.config.gatewayToken) {
        headers['Authorization'] = `Bearer ${this.config.gatewayToken}`;
      }

      const response = await fetch(apiUrl, {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        throw new Error(`API returned ${response.status}: ${response.statusText}`);
      }

      const data = await response.json() as any;
      const first = data.replies?.[0];
      const reply = first?.reply || '';

      console.log(`✅ Agent response: ${reply.substring(0, 100)}...`);

      // ChannelGateway already sends the reply via BaileysAdapter (/send).
      // Only fall back when Python explicitly reports the delivery failed
      // (delivered === false). A missing key must never trigger a second send.
      if (first?.delivered !== false) {
        return null;
      }

      return {
        text: reply,
        quotedMessageId: msg.id,
      };

    } catch (error) {
      console.error('❌ Failed to process message with Agent:', error);
      
      // Return fallback response
      return {
        text: 'ขออภัย เกิดข้อผิดพลาดในการประมวลผล กรุณาลองใหม่อีกครั้ง',
        quotedMessageId: msg.id,
      };
    }
  }

  /**
   * Check if connected (always true for REST API)
   */
  isConnected(): boolean {
    return true;
  }

  /**
   * Disconnect (no-op for REST API)
   */
  disconnect(): void {
    // No-op
  }
}
