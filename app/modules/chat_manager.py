from fastapi import WebSocket

class ConnectionManager:
    def __init__(self):
        self.active_rooms: dict[str, list[WebSocket]] = {}

    async def connect(self, session_id: str, websocket: WebSocket):
        await websocket.accept()
        self.active_rooms.setdefault(session_id, []).append(websocket)

    def disconnect(self, session_id: str, websocket: WebSocket):
        if session_id in self.active_rooms and websocket in self.active_rooms[session_id]:
            self.active_rooms[session_id].remove(websocket)

    async def broadcast_to_room(self, session_id: str, payload: dict):
        for connection in list(self.active_rooms.get(session_id, [])):
            try:
                await connection.send_json(payload)
            except Exception:
                self.disconnect(session_id, connection)

manager = ConnectionManager()
