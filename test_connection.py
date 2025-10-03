import asyncio
from telegram import Bot

async def test():
    bot = Bot(token="8470561044:AAFDj70uLoub-HvMdIz1KDrQ2hok4DaTZ8g")
    try:
        me = await bot.get_me()
        print(f"✅ Bot connected! Username: @{me.username}")
    except Exception as e:
        print(f"❌ Connection failed: {e}")
    finally:
        await bot.shutdown()

asyncio.run(test())