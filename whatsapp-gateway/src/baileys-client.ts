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
  level: process.env.LOG_LEVEL || 'warn',
  transport: {
    target: 'pino-pretty',
    options: { colorize: true },
  },
});

const RECONNECT_BASE_MS = 5_000;
const RECONNECT_MAX_MS = 60_000;
/** Give up auto re-pairing after this many "logged out" cycles in a row. */
const LOGGED_OUT_LIMIT = 3;
/** How many `auth_info_baileys.bak.*` snapshots to keep on disk. */
const SESSION_BACKUPS_KEPT = 3;

export class BaileysClient {
  private socket: WASocket | null = null;
  private config: GatewayConfig;
  private onMessage: ((msg: WhatsAppMessage) => void) | null = null;
  private connectionStatus: ConnectionStatus = { connected: false };
  private statusCallback: ((status: ConnectionStatus) => void) | null = null;

  private starting = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectAttempts = 0;
  private loggedOutStreak = 0;
  /** True when we intentionally stopped retrying (needs /reset). */
  private halted = false;

  constructor(config: GatewayConfig) {
    this.config = config;
  }

  private setStatus(status: ConnectionStatus): void {
    this.connectionStatus = status;
    this.statusCallback?.(status);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  /**
   * Schedule a single reconnect attempt. Never runs two timers at once and
   * backs off so a dead/expired QR does not hammer WhatsApp.
   */
  private scheduleReconnect(reason: string, delayMs?: number): void {
    if (this.halted) return;
    this.clearReconnectTimer();

    const delay =
      delayMs ??
      Math.min(
        RECONNECT_BASE_MS * 2 ** Math.min(this.reconnectAttempts, 4),
        RECONNECT_MAX_MS
      );
    this.reconnectAttempts += 1;

    console.log(
      `🔄 Reconnecting in ${Math.round(delay / 1000)}s (${reason}) [attempt ${this.reconnectAttempts}]`
    );
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.start();
    }, delay);
  }

  /** Move the current auth state aside instead of deleting it. */
  private backupSession(reason: string): void {
    const dir = this.config.sessionPath;
    try {
      if (!fs.existsSync(dir)) return;
      const stamp = new Date()
        .toISOString()
        .replace(/[-:]/g, '')
        .replace(/\..*$/, '');
      const target = `${dir}.bak.${reason}.${stamp}`;
      fs.renameSync(dir, target);
      console.log(`🗄️  Session moved to ${path.basename(target)}`);
      this.pruneSessionBackups();
    } catch (err) {
      console.error('❌ Failed to back up session:', err);
    }
  }

  private pruneSessionBackups(keep = SESSION_BACKUPS_KEPT): void {
    try {
      const resolved = path.resolve(this.config.sessionPath);
      const parent = path.dirname(resolved);
      const prefix = `${path.basename(resolved)}.bak.`;
      const backups = fs
        .readdirSync(parent)
        .filter((name) => name.startsWith(prefix))
        .sort();
      const excess = backups.length - keep;
      for (const name of backups.slice(0, Math.max(0, excess))) {
        fs.rmSync(path.join(parent, name), { recursive: true, force: true });
      }
    } catch (err) {
      console.error('❌ Failed to prune old session backups:', err);
    }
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
   * Start WhatsApp connection (safe to call repeatedly — single flight).
   */
  async start(): Promise<void> {
    if (this.starting) return;
    this.starting = true;
    this.clearReconnectTimer();

    try {
      await this.openSocket();
    } catch (err) {
      console.error('❌ Failed to open WhatsApp socket:', err);
      this.setStatus({ connected: false, error: String(err) });
      this.scheduleReconnect('socket start failed');
    } finally {
      this.starting = false;
    }
  }

  private async openSocket(): Promise<void> {
    const { state, saveCreds } = await useMultiFileAuthState(
      this.config.sessionPath
    );

    const { version } = await fetchLatestBaileysVersion();

    const sock = makeWASocket({
      version,
      auth: state,
      logger: logger as any,
      defaultQueryTimeoutMs: 60000,
      browser: ['Personal-Agent Gateway', 'Chrome', '1.0.0'],
    });
    this.socket = sock;

    // Handle connection updates
    sock.ev.on('connection.update', async (update: Partial<ConnectionState>) => {
      const { connection, lastDisconnect, qr } = update;
      const statusCode = (lastDisconnect?.error as Boom)?.output?.statusCode;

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

        console.log('\n📱 QR ready — scan with WhatsApp → Linked devices');
        this.setStatus({ connected: false, qrCode: qr, qrDataUrl });
      }

      if (connection === 'close') {
        this.socket = null;

        // 401 = unlinked from the phone / device removed. Credentials are dead,
        // so re-connecting with them would just fail forever.
        if (statusCode === DisconnectReason.loggedOut) {
          await this.handleLoggedOut();
          return;
        }

        console.log('\n❌ Connection closed. Reason:', lastDisconnect?.error);
        this.setStatus({
          connected: false,
          error: String(lastDisconnect?.error),
        });
        this.scheduleReconnect('connection closed');
      }

      if (connection === 'open') {
        console.log('\n✅ WhatsApp connected successfully!');

        const me = this.socket?.user;
        this.reconnectAttempts = 0;
        this.loggedOutStreak = 0;
        this.setStatus({
          connected: true,
          phoneNumber: me?.id?.split(':')[0],
        });
      }
    });

    // Handle credentials update
    sock.ev.on('creds.update', saveCreds);

    // Handle incoming messages
    sock.ev.on('messages.upsert', ({ messages }: { messages: WAMessage[] }) => {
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
   * The phone unlinked this device. Point the user at a fresh QR instead of
   * looping on dead credentials, and stop after a few cycles.
   */
  private async handleLoggedOut(): Promise<void> {
    this.loggedOutStreak += 1;
    console.error(
      `\n🔐 WhatsApp session logged out on the phone (${this.loggedOutStreak}/${LOGGED_OUT_LIMIT})`
    );

    if (this.loggedOutStreak > LOGGED_OUT_LIMIT) {
      this.halted = true;
      this.clearReconnectTimer();
      this.setStatus({
        connected: false,
        error:
          'WhatsApp session logged out repeatedly — press "สร้าง QR ใหม่" to link this device again',
      });
      console.error('⏸️  Auto re-pairing stopped. Use the reset button to pair again.');
      return;
    }

    this.backupSession('logged-out');
    this.setStatus({
      connected: false,
      error: 'WhatsApp session logged out — scan the QR to link this device again',
    });
    this.scheduleReconnect('logged out, pairing again', 1_500);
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
   * Stop the socket without unlinking the device.
   *
   * `socket.logout()` removes this companion device on the phone, which forces
   * a QR re-pair on the next start — so a plain restart must only `end()` it.
   */
  async disconnect(): Promise<void> {
    this.halted = true;
    this.clearReconnectTimer();
    const sock = this.socket;
    this.socket = null;
    this.setStatus({ connected: false });
    if (!sock) return;
    try {
      sock.end(undefined);
    } catch {
      // Ignore close errors during shutdown
    }
  }

  /**
   * Clear auth session and restart to generate a fresh QR code.
   * Old credentials are kept as a timestamped backup.
   */
  async resetSession(): Promise<void> {
    this.halted = false;
    this.loggedOutStreak = 0;
    this.reconnectAttempts = 0;
    this.clearReconnectTimer();

    const sock = this.socket;
    this.socket = null;
    try {
      sock?.end(undefined);
    } catch {
      // Ignore close errors during reset
    }
    this.setStatus({ connected: false });

    this.backupSession('reset');
    await this.start();
  }
}
