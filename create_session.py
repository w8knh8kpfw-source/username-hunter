import asyncio
import getpass

from telethon import TelegramClient
from telethon.sessions import StringSession


async def main():
    print("Create a session for the separate Telegram checker account.")
    api_id = int(input("API ID: ").strip())
    api_hash = getpass.getpass("API HASH (input hidden): ").strip()
    phone = input("Phone number with country code: ").strip()

    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.start(phone=phone)
    print("\nSESSION STRING (keep private; never send it to anyone):\n")
    print(client.session.save())
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
