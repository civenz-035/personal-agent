/**
 * Baileys WhatsApp Client
 * Handles WhatsApp Web connection using @whiskeysockets/baileys
 */

import {
  makeWASocket,
  DisconnectReason,
  useMultiFileAuthState,
  fetchLatestBaileysVersion,
  type WASocket,
  type WAMessage,
  type WAMessageKey,
  type ConnectionState,
  type proto,
} from '@whiskeysockets/baileys';
import { Boom } from '@hapi/boom';
import pino from 'pino';
// @ts-ignore qrcode types may be absent in dev environments
import * as QR from 'qrcode';
import * as fs from 'fs';
import * as path from 'path';
import type { WhatsAppMessage, ConnectionStatus, GatewayConfig } from './types.js';

const logger = (pino as any)({
  level: 'info',
  transport: {
    target: 'pino-pretty',
    options: { colorize: true },
  },
});

export class BaileysClient {
  private socket: WASocket | null = null;
  private config: GatewayConfig;
  private onMessage: ((msg: WhatsAppMessage) => void) | null = null;
  private connectionStatus: ConnectionStatus = { connected: false };
  private statusCallback: ((status: ConnectionStatus) => void) | null = null;

  constructor(config: GatewayConfig) {
    this.config = config;
  }

  /**
   * Set callback for incoming messages
   */
  setMessageHandler(handler: (msg: WhatsAppMessage) => void): void {
    this.onMessage = handler;
  }

  /**
   * Set callback for connection status changes
   */
  setStatusCallback(callback: (status: ConnectionStatus) => void): void {
    this.statusCallback = callback;
  }

  /**
   * Start WhatsApp connection
   */
  async start(): Promise<void> {
    const { state, saveCreds } = await useMultiFileAuthState(
      this.config.sessionPath
    );

    const { version } = await fetchLatestBaileysVersion();

    this.socket = makeWASocket({
      version,
      auth: state,
      printQRInTerminal: true,
      logger: logger as any,
      defaultQueryTimeoutMs: 60000,
      browser: ['Personal-Agent Gateway', 'Chrome', '1.0.0'],
    });

    // Handle connection updates
    this.socket.ev.on('connection.update', async (update: Partial<ConnectionState>) => {
      const { connection, lastDisconnect, qr } = update;

      if (qr) {
        // Save QR code as PNG image
        const qrPath = path.join(process.cwd(), 'qr-code.png');
        QR.toFile(qrPath, qr, { 
          width: 400,
          margin: 2,
          color: { dark: '#000000', light: '#ffffff' }
        }, (err: Error | null | undefined) => {
          if (err) {
            console.error('Failed to save QR code:', err);
          } else {
            console.log(`\n✅ QR code saved to: ${qrPath}`);
            console.log('   Open this file in a browser to scan\n');
          }
        });
        
        let qrDataUrl: string | undefined;
        try {
          qrDataUrl = await QR.toDataURL(qr, {
            width: 320,
            margin: 2,
            color: { dark: '#000000', light: '#ffffff' },
          });
        } catch (err) {
          console.error('Failed to generate QR data URL:', err);
        }

        console.log('\n========================================');
        console.log('📱 Scan this QR code with WhatsApp:');
        console.log('   QR code saved to: qr-code.png');
        console.log('========================================\n');
        
        this.connectionStatus = { connected: false, qrCode: qr, qrDataUrl };
        this.statusCallback?.(this.connectionStatus);
      }

      if (connection === 'close') {
        const shouldReconnect = (lastDisconnect?.error as Boom)?.output?.statusCode !== DisconnectReason.loggedOut;
        
        console.log('\n❌ Connection closed. Reason:', lastDisconnect?.error);
        this.connectionStatus = { 
          connected: false, 
          error: String(lastDisconnect?.error) 
        };
        this.statusCallback?.(this.connectionStatus);

        if (shouldReconnect) {
          console.log('🔄 Reconnecting in 5 seconds...');
          setTimeout(() => this.start(), 5000);
        }
      }

      if (connection === 'open') {
        console.log('\n✅ WhatsApp connected successfully!');
        
        // Get phone number
        const me = this.socket?.user;
        this.connectionStatus = { 
          connected: true, 
          phoneNumber: me?.id?.split(':')[0] 
        };
        this.statusCallback?.(this.connectionStatus);
      }
    });

    // Handle credentials update
    this.socket.ev.on('creds.update', saveCreds);

    // Handle incoming messages
    this.socket.ev.on('messages.upsert', ({ messages }: { messages: WAMessage[] }) => {
      for (const msg of messages) {
        const parsed = this.parseMessage(msg);
        if (parsed && this.shouldProcessMessage(parsed)) {
          console.log(`\n📩 Message from ${parsed.from}: ${parsed.text.substring(0, 50)}...`);
          this.onMessage?.(parsed);
        }
      }
    });
  }

  /**
   * Parse Baileys message to our format
   */
  private parseMessage(msg: WAMessage): WhatsAppMessage | null {
    if (!msg.key || msg.key.fromMe) return null;

    const from = msg.key.remoteJid || '';
    const msgType = Object.keys(msg.message || {}).find((k) => !['senderKeyDistributionMessage', 'messageContextInfo'].includes(k));

    // Skip protocol messages (system messages)
    if (!msgType || msgType === 'protocolMessage') return null;

    let text = '';
    
    if (msgType === 'conversation') {
      text = msg.message?.conversation || '';
    } else if (msgType === 'extendedTextMessage') {
      text = msg.message?.extendedTextMessage?.text || '';
    } else if (msgType === 'imageMessage') {
      text = msg.message?.imageMessage?.caption || '[Image]';
    } else if (msgType === 'videoMessage') {
      text = msg.message?.videoMessage?.caption || '[Video]';
    } else if (msgType === 'audioMessage') {
      text = '[Voice Message]';
    } else if (msgType === 'documentMessage') {
      text = `[Document: ${msg.message?.documentMessage?.fileName || 'unknown'}]`;
    } else {
      text = `[${msgType}]`;
    }

    if (!text) return null;

    return {
      id: msg.key.id || '',
      from: from, // Keep full JID (e.g., 66812345678@s.whatsapp.net or 207163888804045@s.whatsapp.net)
      to: this.socket?.user?.id?.split(':')[0] || '',
      text: text.trim(),
      timestamp: msg.messageTimestamp as number || Date.now(),
      type: msgType.replace('Message', '') as any,
      quotedMessageId: msg.message?.extendedTextMessage?.contextInfo?.stanzaId || undefined,
      raw: msg,
    };
  }

  /**
   * Check if message should be processed
   */
  private shouldProcessMessage(msg: WhatsAppMessage): boolean {
    // Skip group messages (contain @g.us)
    if (msg.from.includes('@g.us')) {
      console.log('⏭️ Skipping group message');
      return false;
    }

    // Skip status messages
    if (msg.from === 'status@broadcast') {
      return false;
    }

    // Check allowed senders (compare numeric part only)
    if (this.config.allowedSenders.length > 0) {
      const senderNumber = msg.from.split('@')[0];
      const isAllowed = this.config.allowedSenders.some(
        (allowed) => senderNumber.includes(allowed.replace(/[^0-9]/g, ''))
      );
      if (!isAllowed) {
        console.log(`⏭️ Message from unauthorized sender: ${msg.from}`);
        return false;
      }
    }

    return true;
  }

  /**
   * Send typing/paused presence indicator to a chat
   */
  async setTyping(to: string, typing: boolean): Promise<void> {
    if (!this.socket) return;
    const recipient = to.includes('@') ? to : `${to}@s.whatsapp.net`;
    try {
      await this.socket.sendPresenceUpdate(typing ? 'composing' : 'paused', recipient);
    } catch {
      // Presence updates are best-effort; ignore transient socket errors
    }
  }

  /**
   * Send a text message
   */
  async sendMessage(to: string, text: string, quotedMessageId?: string): Promise<string | null> {
    if (!this.socket) {
      throw new Error('WhatsApp not connected');
    }

    // Format recipient - to should already be a full JID from parseMessage
    // But if it's just a number, add @s.whatsapp.net
    const recipient = to.includes('@') ? to : `${to}@s.whatsapp.net`;

    const options: any = {};
    
    // Add quoted message if provided
    if (quotedMessageId) {
      options.quoted = {
        key: {
          id: quotedMessageId,
          remoteJid: recipient,
          fromMe: false,
        },
        message: {},
      };
    }

    try {
      const result = await this.socket.sendMessage(recipient, { text }, options);
      return result?.key?.id || null;
    } catch (error) {
      console.error('❌ Failed to send message:', error);
      throw error;
    }
  }

  /**
   * Get current connection status
   */
  getStatus(): ConnectionStatus {
    return this.connectionStatus;
  }

  /**
   * Disconnect from WhatsApp
   */
  async disconnect(): Promise<void> {
    if (this.socket) {
      await this.socket.logout();
      this.socket = null;
      this.connectionStatus = { connected: false };
      this.statusCallback?.(this.connectionStatus);
    }
  }

  /**
   * Clear auth session and restart to generate a fresh QR code
   */
  async resetSession(): Promise<void> {
    try {
      this.socket?.end(undefined);
    } catch {
      // Ignore close errors during reset
    }
    this.socket = null;
    this.connectionStatus = { connected: false };
    try {
      if (fs.existsSync(this.config.sessionPath)) {
        fs.rmSync(this.config.sessionPath, { recursive: true, force: true });
      }
    } catch (err) {
      console.error('Failed to clear session path:', err);
    }
    await this.start();
  }
}
