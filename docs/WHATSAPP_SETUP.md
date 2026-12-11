# WhatsApp Integration Setup Guide

เชื่อมต่อ Personal Agent กับ WhatsApp ผ่าน AWS End User Messaging Social

## สรุปสิ่งที่สร้างไว้แล้ว

ผมได้สร้างไฟล์สำคัญๆ นี้ไว้แล้ว:

| ไฟล์ | หน้าที่ |
|------|---------|
| `app/providers/whatsapp_provider.py` | จัดการ connection กับ WhatsApp API |
| `app/api/routes/whatsapp.py` | REST API endpoints สำหรับ webhook และส่งข้อความ |
| `app/tools/builtin/whatsapp_tools.py` | Tools ให้ Agent ใช้งาน |
| `scripts/setup_whatsapp.py` | Script ช่วย setup |
| `.env.whatsapp.example` | Template config |

## ขั้นตอนการ Setup

### 1. Check AWS Account

```bash
# ตรวจสอบว่าใช้งาน AWS ได้
aws sts get-caller-identity

# Check ว่า service พร้อมใช้งานหรือยัง
aws freetier get-account-plan-state
```

### 2. สร้าง WhatsApp Channel ใน AWS

**วิธีที่ 1: AWS Console (ง่ายกว่า)**
1. ไปที่ AWS Console → ค้นหา "End User Messaging Social"
2. Click "Create channel" → เลือก "WhatsApp"
3. ใส่เบอร์โทรที่จะใช้ (ต้อง verify)
4. รอ Meta ตรวจสอบ (1-2 วัน)

**วิธีที่ 2: AWS CLI**
```bash
aws socialmessaging create-whatsapp-channel \
    --phone-number "+66812345678"
```

### 3. รับ API Credentials

ใน AWS Console:
- ไปที่ Channel → API Keys
- สร้าง API Key ใหม่
- **เก็บ API Key ไว้ให้ดี** (แสดงครั้งเดียว)

### 4. ตั้งค่า Webhook

ใน AWS Console → Channel Settings → Webhooks:
- **Webhook URL**: `https://your-domain.com/whatsapp/webhook`
- **Verify Token**: สร้างเอง (random string)

### 5. Update .env

```bash
# คัดลอก template
cp .env.whatsapp.example .env.whatsapp

# Edit แล้ว merge เข้า .env หลัก
```

เพิ่มเข้าไปใน `.env`:
```env
WHATSAPP_AWS_REGION=ap-southeast-1
WHATSAPP_CHANNEL_ID=your-channel-id
WHATSAPP_API_KEY=your-api-key
WHATSAPP_WEBHOOK_VERIFY_TOKEN=your-verify-token
```

### 6. ทดสอบ

```bash
# Restart server
python -m app.main

# Check health
curl http://localhost:8000/whatsapp/health

# ส่งข้อความทดสอบ
curl -X POST http://localhost:8000/whatsapp/send \
  -H "Content-Type: application/json" \
  -d '{"to": "+66812345678", "text": "Hello!"}'
```

## API Endpoints

| Method | Endpoint | คำอธิบาย |
|--------|----------|---------|
| GET | `/whatsapp/webhook` | Webhook verification |
| POST | `/whatsapp/webhook` | รับข้อความจาก WhatsApp |
| GET | `/whatsapp/health` | เช็คสถานะ |
| POST | `/whatsapp/send` | ส่งข้อความ |
| POST | `/whatsapp/send-template` | ส่ง template |
| GET | `/whatsapp/status/{id}` | เช็คสถานะข้อความ |

## Tools ที่ Agent ใช้ได้

- `send_whatsapp_message` - ส่งข้อความ
- `send_whatsapp_template` - ส่ง template (สำหรับ contact ใหม่)
- `get_whatsapp_status` - เช็ค connection

## การใช้งานจริง

### Flow 1: รับข้อความ → Agent ตอบ

1. ลูกค้าส่งข้อความมา WhatsApp
2. AWS ส่ง webhook ไปที่ `/whatsapp/webhook`
3. Provider แปลงเป็น message format
4. AgentLoop รับข้อความและประมวลผล
5. Agent ใช้ tool `send_whatsapp_message` ตอบกลับ

### Flow 2: Agent ส่ง notification

1. Agent เรียกใช้ `send_whatsapp_message`
2. Provider ส่งผ่าน AWS API
3. ลูกค้าได้รับข้อความ

## ข้อจำกัดที่ต้องรู้

### WhatsApp Business Policy

- **24-hour window**: ถ้าลูกค้าไม่ส่งข้อความมาเกิน 24 ชั่วโมง ต้องใช้ **Template** เท่านั้น
- **Template approval**: ต้องสร้างและรอ Meta อนุมัติก่อนใช้
- **Rate limits**: ขึ้นกับ tier ของ business account

### New AWS Experience Constraints

- สร้าง resources ได้เฉพาะใน project region ที่กำหนด
- ต้อง activate advanced features ถ้าอยู่บน Free Tier

## Troubleshooting

### Webhook ไม่ทำงาน

1. Check verify token ตรงกันไหม
2. Check URL เป็น HTTPS
3. Check firewall/security group
4. ดู logs: `grep -i webhook logs/`

### ส่งข้อความไม่ได้

1. Check API key ถูกต้อง
2. Check channel ID
3. Check phone number format (+countrycode)
4. ดู error จาก AWS: `aws socialmessaging get-channel --channel-id xxx`

### Message ไม่ถึง

1. Check ว่าลูกค้า block เบอร์หรือไม่
2. Check WhatsApp Business status ใน Meta Business Manager
3. Check quality rating

## Reference

- AWS Docs: https://docs.aws.amazon.com/social-messaging/
- Meta WhatsApp Business API: https://developers.facebook.com/docs/whatsapp/
