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
  type ConnectionState,
} from '@whiskeysockets/baileys';
import { Boom } from '@hapi/boom';
import * as QR from 'qrcode';
import * as path from 'path';
import type { WhatsAppMessage, ConnectionStatus, GatewayConfig } from './types.js';

// Simple logger compatible with Baileys
const logger: any = {
  info: (msg: string, ...args: any[]) => console.log('[INFO]', msg, ...args),
  warn: (msg: string, ...args: any[]) => console.warn('[WARN]', msg, ...args),
  error: (msg: string, ...args: any[]) => console.error('[ERROR]', msg, ...args),
  debug: (msg: string, ...args: any[]) => console.log('[DEBUG]', msg, ...args),
  trace: (msg: string, ...args: any[]) => console.log('[TRACE]', msg, ...args),
  child: () => logger,
  level: 'info',
};

export class BaileysClient {
  private socket: WASocket | null = null;
  private config: GatewayConfig;
  private onMessage: ((msg: WhatsAppMessage) => void) | null = null;
  private connectionStatus: ConnectionStatus = { connected: false };
  private statusCallback: ((status: ConnectionStatus) => void) | null = null;

  constructor(config: GatewayConfig) {
    this.config = config;
  }

  setMessageHandler(handler: (msg: WhatsAppMessage) => void): void {
    this.onMessage = handler;
  }

  setStatusCallback(callback: (status: ConnectionStatus) => void): void {
    this.statusCallback = callback;
  }

  async start(): Promise<void> {
    const { state, saveCreds } = await useMultiFileAuthState(
      this.config.sessionPath
    );

    const { version } = await fetchLatestBaileysVersion();

    this.socket = makeWASocket({
      version,
      auth: state,
      printQRInTerminal: false,
      logger: logger as any,
      defaultQueryTimeoutMs: 60000,
      browser: ['Personal-Agent Gateway', 'Chrome', '1.0.0'],
    });

    this.socket.ev.on('connection.update', async (update: Partial<ConnectionState>) => {
      const { connection, lastDisconnect, qr } = update;

      if (qr) {
        const qrPath = path.join(process.cwd(), 'qr-code.png');
        QR.toFile(qrPath, qr, { 
          width: 400,
          margin: 2,
          color: { dark: '#000000', light: '#ffffff' }
        }, (err: Error | null | undefined) => {
          if (err) {
            console.error('Failed to save QR code:', err);
          } else {
            console.log('QR code saved to:', qrPath);
          }
        });
        
        console.log('\nScan QR code from: qr-code.png');
        this.connectionStatus = { connected: false, qrCode: qr };
        this.statusCallback?.(this.connectionStatus);
      }

      if (connection === 'close') {
        const shouldReconnect = (lastDisconnect?.error as Boom)?.output?.statusCode !== DisconnectReason.loggedOut;
        
        console.log('\nConnection closed. Reason:', lastDisconnect?.error);
        this.connectionStatus = { 
          connected: false, 
          error: String(lastDisconnect?.error) 
        };
        this.statusCallback?.(this.connectionStatus);

        if (shouldReconnect) {
          console.log('Reconnecting in 5 seconds...');
          setTimeout(() => this.start(), 5000);
        }
      }

      if (connection === 'open') {
        console.log('\nWhatsApp connected successfully!');
        const me = this.socket?.user;
        this.connectionStatus = { 
          connected: true, 
          phoneNumber: me?.id?.split(':')[0] 
        };
        this.statusCallback?.(this.connectionStatus);
      }
    });

    this.socket.ev.on('creds.update', saveCreds);

    this.socket.ev.on('messages.upsert', ({ messages }: { messages: WAMessage[] }) => {
      for (const msg of messages) {
        const parsed = this.parseMessage(msg);
        if (parsed && this.shouldProcessMessage(parsed)) {
          console.log('\nMessage from', parsed.from + ':', parsed.text.substring(0, 50) + '...');
          this.onMessage?.(parsed);
        }
      }
    });
  }

  private parseMessage(msg: WAMessage): WhatsAppMessage | null {
    if (!msg.key || msg.key.fromMe) return null;

    const from = msg.key.remoteJid || '';
    const msgType = Object.keys(msg.message || {}).find((k) => !['senderKeyDistributionMessage', 'messageContextInfo'].includes(k));

    if (!msgType) return null;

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
      text = '[Document: ' + (msg.message?.documentMessage?.fileName || 'unknown') + ']';
    } else {
      text = '[' + msgType + ']';
    }

    if (!text) return null;

    return {
      id: msg.key.id || '',
      from: from,
      to: this.socket?.user?.id?.split(':')[0] || '',
      text: text.trim(),
      timestamp: msg.messageTimestamp as number || Date.now(),
      type: msgType.replace('Message', '') as any,
      quotedMessageId: msg.message?.extendedTextMessage?.contextInfo?.stanzaId || undefined,
      raw: msg,
    };
  }

  private shouldProcessMessage(msg: WhatsAppMessage): boolean {
    if (msg.from.includes('@g.us')) {
      console.log('Skipping group message');
      return false;
    }

    if (msg.from === 'status@broadcast') {
      return false;
    }

    if (this.config.allowedSenders.length > 0) {
      const senderNumber = msg.from.split('@')[0];
      const isAllowed = this.config.allowedSenders.some(
        (allowed) => senderNumber.includes(allowed.replace(/[^0-9]/g, ''))
      );
      if (!isAllowed) {
        console.log('Message from unauthorized sender:', msg.from);
        return false;
      }
    }

    return true;
  }

  async sendMessage(to: string, text: string, quotedMessageId?: string): Promise<string | null> {
    if (!this.socket) {
      throw new Error('WhatsApp not connected');
    }

    const recipient = to.includes('@') ? to : to + '@s.whatsapp.net';

    const options: any = {};
    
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
      console.error('Failed to send message:', error);
      throw error;
    }
  }

  getStatus(): ConnectionStatus {
    return this.connectionStatus;
  }

  async disconnect(): Promise<void> {
    if (this.socket) {
      await this.socket.logout();
      this.socket = null;
      this.connectionStatus = { connected: false };
      this.statusCallback?.(this.connectionStatus);
    }
  }
}