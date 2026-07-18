import asyncio
from server import start_server

async def main():
    await start_server()

if __name__ == "__main__":
    asyncio.run(main())

# if __name__ == "__main__":
#     print("Playing audio...")
#     play_audio("sample1.wav")
#     print("Finished!")