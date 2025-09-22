from pydantic import BaseModel
from typing import Literal, Any

class ClientMessage(BaseModel):
    type: Literal["user_text", "rating"]
    text: str | None = None
    value: int | None = None

class BotMessage(BaseModel):
    type: Literal["bot_text", "state", "end", "error"]
    text: str | None = None
    state: str | None = None
    summary: str | None = None
    ticket_id: str | None = None
    data: dict[str, Any] | None = None

class Ticket(BaseModel):
    ticket_id: str
    session_id: str
    customer_id: str | None = None
    rating: int | None = None
    notes: str | None = None

class LLMDecision(BaseModel):
    state: str
    bot_text: str | None = None
    end: bool | None = None
    rating: int | None = None
    action: Literal["create_ticket", "escalate_manager", None] | None = None
    offer: str | None = None
    ticket_notes: str | None = None

class ManagerDecision(LLMDecision):
    pass
