"""Setup assistant for WhatsApp integration.

This script guides you through:
1. Checking AWS credentials
2. Creating AWS End User Messaging resources
3. Configuring webhooks
4. Testing the connection
"""

import sys
import json
from pathlib import Path

def print_header(text):
    print("\n" + "="*60)
    print(f"  {text}")
    print("="*60)

def print_step(step, text):
    print(f"\n  [{step}] {text}")

def main():
    print_header("WhatsApp Gateway Setup Assistant")
    
    print("""
This script helps you connect your Personal Agent to WhatsApp using
AWS End User Messaging Social service.

Prerequisites:
- AWS account with End User Messaging Social access
- Business phone number (can use personal for testing)
- Domain with HTTPS for webhook endpoint
""")
    
    input("\nPress Enter to continue...")
    
    # Step 1: Check AWS
    print_step("1", "Check AWS Credentials")
    print("   Run: aws sts get-caller-identity")
    print("   Should show your Account ID and User ARN")
    
    input("\nVerify credentials are working, then press Enter...")
    
    # Step 2: Create Channel
    print_step("2", "Create WhatsApp Channel in AWS")
    print("""
   a. Go to AWS Console → End User Messaging Social
   b. Click "Create channel"
   c. Select "WhatsApp" as the channel type
   d. Follow the verification process for your phone number
   e. Note down the Channel ID
   
   Or use AWS CLI:
   aws socialmessaging create-whatsapp-channel \\
       --phone-number "+66xxxxxxxxx"
""")
    
    channel_id = input("\nEnter your Channel ID: ").strip()
    
    # Step 3: Get API credentials
    print_step("3", "Generate API Credentials")
    print("""
   In AWS Console:
   a. Go to your channel details
   b. Click "Create API key"
   c. Copy the API key (store it securely!)
   d. Note the API endpoint URL
""")
    
    api_key = input("Enter your API Key: ").strip()
    
    # Step 4: Configure webhook
    print_step("4", "Configure Webhook")
    print("""
   Your webhook URL should be:
   https://<your-domain>/whatsapp/webhook
   
   In AWS Console:
   a. Go to Channel Settings → Webhooks
   b. Add webhook URL
   c. Copy the verify token below
""")
    
    import secrets
    verify_token = secrets.token_urlsafe(32)
    print(f"\n   Recommended Verify Token: {verify_token}")
    
    input("\nPress Enter after configuring webhook...")
    
    # Step 5: Update .env
    print_step("5", "Update Environment Configuration")
    
    env_content = f"""# WhatsApp Configuration
WHATSAPP_AWS_REGION=ap-southeast-1
WHATSAPP_CHANNEL_ID={channel_id}
WHATSAPP_API_KEY={api_key}
WHATSAPP_WEBHOOK_VERIFY_TOKEN={verify_token}
"""
    
    env_path = Path(".env")
    backup_path = Path(".env.backup")
    
    if env_path.exists():
        if input("\n.env exists. Create backup? (y/n): ").lower() == 'y':
            backup_path.write_text(env_path.read_text())
            print("   Backup saved to .env.backup")
    
    print("\n   Add these lines to your .env file:")
    print("   " + "-"*50)
    for line in env_content.strip().split('\n'):
        print(f"   {line}")
    print("   " + "-"*50)
    
    # Step 6: Test
    print_step("6", "Test Connection")
    print("""
   After saving .env and restarting the server:
   
   curl http://localhost:8000/whatsapp/health
   
   Should return: {"status": "ready", ...}
   
   Send a test message:
   curl -X POST http://localhost:8000/whatsapp/send \\
        -H "Content-Type: application/json" \\
        -d '{"to": "+66xxxxxxxx", "text": "Hello from Agent!"}'
""")
    
    print_header("Setup Complete!")
    print("""
Next steps:
1. Add WhatsApp config to your .env file
2. Restart your personal-agent server
3. Send a message to your WhatsApp number
4. Check /ui/ for incoming messages

For troubleshooting, check logs:
   python -m app.main 2>&1 | grep -i whatsapp
""")

if __name__ == "__main__":
    main()
