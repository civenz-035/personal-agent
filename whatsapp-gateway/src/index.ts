/**
 * WhatsApp Gateway for Personal-Agent
 * Main entry point
 * 
 * Usage:
 *   npm run dev       # Start with QR code
 *   npm run build     # Build TypeScript
 *   npm start         # Run compiled version
 */

import { createServer, type IncomingMessage, type ServerResponse } from 'http';
import { BaileysClient } from './baileys-client.js';
import { AgentBridge } from './agent-bridge.js';
import type { GatewayConfig, WhatsAppMessage } from './types.js';

// Configuration from environment
const config: GatewayConfig = {
  agentWsUrl: process.env.AGENT_WS_URL || 'ws://100.119.5.0:8000',
  agentApiUrl: process.env.AGENT_API_URL || 'http://100.119.5.0:8000',
  sessionPath: process.env.SESSION_PATH || './auth_info_baileys',
  allowedSenders: process.env.ALLOWED_SENDERS?.split(',').map(s => s.trim()) || [],
  ownerNumber: process.env.OWNER_NUMBER,
  gatewayToken: process.env.GATEWAY_TOKEN || process.env.BAILEYS_GATEWAY_TOKEN,
};

// HTTP server port for this gateway
const GATEWAY_PORT = parseInt(process.env.GATEWAY_PORT || '3001');

console.log('========================================');
console.log('  WhatsApp Gateway for Personal-Agent');
console.log('========================================\n');

// Initialize components
const baileys = new BaileysClient(config);
const bridge = new AgentBridge(config);

// Connect to Personal-Agent
bridge.connect();

// Set up message handler
baileys.setMessageHandler(async (msg: WhatsAppMessage) => {
  console.log(`\n📩 Processing message from ${msg.from}`);
  
  try {
    await baileys.setTyping(msg.from, true);
    // Send to Agent and get response
    const response = await bridge.processMessage(msg);
    
    if (response?.text) {
      // Send response back to WhatsApp
      const sent = await baileys.sendMessage(
        msg.from,
        response.text,
        response.quotedMessageId
      );
      
      if (sent) {
        console.log(`✅ Reply sent: ${response.text.substring(0, 50)}...`);
      }
    }
  } catch (error) {
    console.error('❌ Error processing message:', error);
    
    // Send error message to user
    try {
      await baileys.sendMessage(
        msg.from,
        '❌ เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง',
        msg.id
      );
    } catch (sendError) {
      console.error('❌ Failed to send error message:', sendError);
    }
  } finally {
    await baileys.setTyping(msg.from, false);
  }
});

// Set up status handler
baileys.setStatusCallback((status) => {
  if (status.connected) {
    console.log(`\n📱 Connected as: ${status.phoneNumber}`);
  } else if (status.qrCode) {
    console.log('\n📱 Please scan QR code with WhatsApp');
  } else if (status.error) {
    console.log(`\n❌ Connection error: ${status.error}`);
  }
});

// Start WhatsApp connection
console.log('🚀 Starting WhatsApp Gateway...\n');
baileys.start().catch(console.error);

// ============ HTTP Server for receiving messages from Personal-Agent ============

const httpServer = createServer(async (req: IncomingMessage, res: ServerResponse) => {
  const url = req.url || '/';
  const method = req.method || 'GET';

  // CORS headers
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization');

  if (method === 'OPTIONS') {
    res.writeHead(200);
    res.end();
    return;
  }

  // Health check
  if (url === '/health' && method === 'GET') {
    const status = baileys.getStatus();
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({
      status: 'ok',
      connected: status.connected,
      phoneNumber: status.phoneNumber,
    }));
    return;
  }

  // Auth helper for protected endpoints (/send, /status)
  const isAuthorized = (): boolean => {
    if (!config.gatewayToken) return true;
    const auth = req.headers['authorization'] || '';
    return auth === `Bearer ${config.gatewayToken}`;
  };

  // Send message endpoint (called by Personal-Agent's BaileysAdapter)
  if (url === '/send' && method === 'POST') {
    if (!isAuthorized()) {
      res.writeHead(401, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'Unauthorized' }));
      return;
    }
    let body = '';
    req.on('data', chunk => body += chunk.toString());
    req.on('end', async () => {
      try {
        const data = JSON.parse(body);
        const { to, text, quotedMessageId } = data;

        if (!to || !text) {
          res.writeHead(400, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ error: 'Missing "to" or "text"' }));
          return;
        }

        const messageId = await baileys.sendMessage(to, text, quotedMessageId);
        
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({
          success: true,
          message_id: messageId,
        }));
      } catch (error) {
        console.error('❌ Error sending message via HTTP:', error);
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: String(error) }));
      }
    });
    return;
  }

  // Status endpoint
  if (url === '/status' && method === 'GET') {
    if (!isAuthorized()) {
      res.writeHead(401, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'Unauthorized' }));
      return;
    }
    const status = baileys.getStatus();
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(status));
    return;
  }

  // Reset session endpoint (clears auth state and generates a fresh QR code)
  if (url === '/reset' && method === 'POST') {
    if (!isAuthorized()) {
      res.writeHead(401, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'Unauthorized' }));
      return;
    }
    try {
      await baileys.resetSession();
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ success: true }));
    } catch (error) {
      res.writeHead(500, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: String(error) }));
    }
    return;
  }

  // 404 for unknown routes
  res.writeHead(404, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify({ error: 'Not found' }));
});

httpServer.listen(GATEWAY_PORT, () => {
  console.log(`🌐 Gateway HTTP server listening on port ${GATEWAY_PORT}`);
});

// Graceful shutdown
const shutdown = async () => {
  console.log('\n\n🛑 Shutting down...');
  httpServer.close();
  bridge.disconnect();
  await baileys.disconnect();
  process.exit(0);
};

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

// Baileys throws `Boom('Connection Closed')` from background keep-alive/query
// sends once a socket dies. Without a guard that becomes an uncaught exception
// and systemd restarts the whole gateway every 10s (389 restarts on 2026-12-12).
// Log it and let the connection handler drive reconnection instead.
process.on('unhandledRejection', (reason) => {
  console.error('⚠️  Unhandled rejection (ignored, reconnect logic handles it):', reason);
});
process.on('uncaughtException', (err) => {
  console.error('⚠️  Uncaught exception (ignored, reconnect logic handles it):', err);
});

console.log('\n📌 Configuration:');
console.log(`   Agent API: ${config.agentApiUrl}`);
console.log(`   Agent WS:  ${config.agentWsUrl}`);
console.log(`   Session:   ${config.sessionPath}`);
console.log(`   Gateway:   http://localhost:${GATEWAY_PORT}`);
console.log(`   Log level: ${process.env.LOG_LEVEL || 'warn'}`);
console.log(`   Allowed:   ${config.allowedSenders.length > 0 ? config.allowedSenders.join(', ') : 'All'}`);
console.log('');
