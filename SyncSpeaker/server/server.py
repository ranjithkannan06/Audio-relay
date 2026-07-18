import asyncio
import websockets

clients = set()

async def handler(websocket):
    print("Mobile connected")
    clients.add(websocket)

    try:
        await websocket.wait_closed()

    finally:
        clients.remove(websocket)
        print("Mobile Disconnected")

async def start_server():
    server = await websockets.serve(handler, "0.0.0.0",8765)
    print("Server running in the port 8765")
    await server.wait_closed()
    