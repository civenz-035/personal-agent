# WhatsApp Gateway for Personal-Agent

Lightweight WhatsApp gateway using Baileys (unofficial WhatsApp Web API) to connect Personal-Agent with WhatsApp.

## Features

- ✅ Free - No API costs
- ✅ No Meta Business account required
- ✅ Works with personal WhatsApp number
- ✅ QR code authentication
- ✅ Auto-reconnect on disconnect
- ✅ Owner-only mode (restrict to specific numbers)

## Quick Start

```bash
# Install dependencies
npm install

# Start gateway (shows QR code)
npm run dev

# Build for production
npm run build
npm start
```

## Configuration

Set environment variables or create `.env` file:

```env
# Personal-Agent API URL
AGENT_API_URL=http://localhost:8765

# Personal-Agent WebSocket URL (optional, for streaming)
AGENT_WS_URL=ws://localhost:8765

# Session storage path
SESSION_PATH=./auth_info_baileys

# Allowed sender numbers (comma-separated, empty = all)
ALLOWED_SENDERS=66812345678,66823456789

# Owner's number (highest priority)
OWNER_NUMBER=66812345678
```

## How It Works

```
WhatsApp User → Baileys Gateway → Personal-Agent → AI Response → Baileys Gateway → WhatsApp User
```

1. **Scan QR Code** - Gateway generates QR code on first run
2. **Receive Message** - Baileys listens for incoming messages
3. **Process** - Message sent to Personal-Agent REST API
4. **Reply** - Response sent back to WhatsApp

## API Endpoints Used

Gateway calls these Personal-Agent endpoints:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/chat` | POST | Send message to agent |

## Security

- **Allowed Senders** - Restrict who can use the bot
- **Local Session** - Auth data stored locally only
- **No Cloud** - Direct connection, no third-party servers

## Troubleshooting

### QR Code Not Showing
- Ensure terminal supports UTF-8
- Try `npm run dev` with a larger terminal window

### Frequent Disconnects
- Baileys auto-reconnects (up to 10 times)
- Check internet connection stability
- WhatsApp may rate-limit if active on other device

### Account Ban Warning
⚠️ Using unofficial WhatsApp API may violate ToS. Use at your own risk.
- Use a secondary number if possible
- Don't send spam or bulk messages
- Keep message frequency reasonable

## Commands

| Command | Description |
|---------|-------------|
| `npm run dev` | Start in development mode (with QR) |
| `npm run build` | Compile TypeScript |
| `npm start` | Run compiled version |
| `npm run clean` | Delete build and session files |

## License

MIT
