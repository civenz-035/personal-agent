/**
 * Types for WhatsApp Gateway
 */

export interface WhatsAppMessage {
  id: string;
  from: string;
  to: string;
  text: string;
  timestamp: number;
  type: 'text' | 'image' | 'video' | 'audio' | 'document' | 'sticker';
  quotedMessageId?: string;
  senderName?: string;
  raw?: any;
}

export interface SendMessageRequest {
  to: string;
  text: string;
  quotedMessageId?: string;
}

export interface AgentResponse {
  text: string;
  quotedMessageId?: string;
}

export interface GatewayConfig {
  /** Personal-Agent WebSocket URL */
  agentWsUrl: string;
  /** Personal-Agent REST API URL */
  agentApiUrl: string;
  /** Session storage path */
  sessionPath: string;
  /** Allowed sender numbers (empty = all allowed) */
  allowedSenders: string[];
  /** Owner's WhatsApp number (highest priority) */
  ownerNumber?: string;
  /** Shared bearer token for gateway <-> personal-agent auth */
  gatewayToken?: string;
}

export interface ConnectionStatus {
  connected: boolean;
  qrCode?: string;
  qrDataUrl?: string;
  phoneNumber?: string;
  error?: string;
}
