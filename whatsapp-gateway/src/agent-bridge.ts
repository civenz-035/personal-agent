/**
 * Agent Bridge
 * Connects WhatsApp Gateway to Personal-Agent via WebSocket and REST API
 */

import WebSocket from 'ws';
import type { WhatsAppMessage, AgentResponse, GatewayConfig } from './types.js';

export class AgentBridge {
  private config: GatewayConfig;
  private ws: WebSocket | null = null;
  private reconnectAttempts = 0;
  private maxReconnectAttempts = 10;

  constructor(config: GatewayConfig) {
    this.config = config;
  }

  /**
   * Connect to Personal-Agent WebSocket
   */
  connect(): void {
    this.connectWebSocket();
  }

  private connectWebSocket(): void {
    const wsUrl = this.config.agentWsUrl;
    
    console.log(`🔌 Connecting to Personal-Agent: ${wsUrl}`);
    
    this.ws = new WebSocket(wsUrl);

    this.ws.on('open', () => {
      console.log('✅ Connected to Personal-Agent WebSocket');
      this.reconnectAttempts = 0;
    });

    this.ws.on('message', (data: WebSocket.Data) => {
      console.log('📨 Received from Agent:', data.toString().substring(0, 100));
    });

    this.ws.on('error', (error: Error) => {
      console.error('❌ WebSocket error:', error.message);
    });

    this.ws.on('close', () => {
      console.log('🔴 WebSocket connection closed');
      this.attemptReconnect();
    });
  }

  private attemptReconnect(): void {
    if (this.reconnectAttempts < this.maxReconnectAttempts) {
      this.reconnectAttempts++;
      console.log(`🔄 Reconnecting in ${this.reconnectAttempts * 2}s (attempt ${this.reconnectAttempts}/${this.maxReconnectAttempts})`);
      setTimeout(() => this.connectWebSocket(), this.reconnectAttempts * 2000);
    } else {
      console.error('❌ Max reconnection attempts reached. Falling back to REST API only.');
    }
  }

  /**
   * Send message to Personal-Agent and get response
   * Uses REST API for simplicity (WebSocket can be used for streaming)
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
      const response = await fetch(apiUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        throw new Error(`API returned ${response.status}: ${response.statusText}`);
      }

      const data = await response.json() as any;
      
      // Extract reply from the first processed message
      const reply = data.replies?.[0]?.reply || '';
      
      console.log(`✅ Agent response: ${reply.substring(0, 100)}...`);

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
   * Check if WebSocket is connected
   */
  isConnected(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  /**
   * Disconnect WebSocket
   */
  disconnect(): void {
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }
}
