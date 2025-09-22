from __future__ import annotations
import json
from typing import Any, Dict
from pydantic import ValidationError
from .prompts import MANAGER_SYSTEM_PROMPT, STATE_AGENT_STYLE, STATE_PROMPTS
from ..schemas import LLMDecision

async def manager_decide(llm, session: Dict[str, Any], user_text: str | None) -> LLMDecision:
    messages = session.get("messages", [])[-12:]
    state = session.get("state")
    meta = {
        "customer_id": session.get("customer_id"),
        "customer_name": session.get("customer_name"),
        "rating": session.get("rating"),
        "state": session.get("state"),
    }
    
    prompt_user = (
        "Decide the next state and actions. Return ONLY JSON per schema.\n"
        f"Session meta: {meta}\n"
        f"Last user text: {user_text or ''}\n"
        f"Recent conversation: {[(m.get('role'), m.get('content')) for m in messages]}"
    )
    
    content = await llm.complete([
        {"role": "system", "content": MANAGER_SYSTEM_PROMPT.format(current_state=state.strip())},
        {"role": "user", "content": prompt_user},
    ])
    
    # Parse as JSON
    try:
        data = json.loads(content)
    except Exception:
        try:
            start = content.find('{')
            end = content.rfind('}')
            data = json.loads(content[start:end+1]) if start != -1 and end != -1 else {}
        except Exception:
            data = {}
    
    try:
        return LLMDecision(**data)
    except ValidationError:
        return LLMDecision(state=session.get("state") or "INIT", end=False)

async def state_agent_reply(llm, state: str, session: Dict[str, Any], user_text: str | None, store=None) -> str:
    """Generate reply using single LLM call that returns both plain text and SSML."""
    
    instr = STATE_PROMPTS.get(state) or "Reply briefly."
    meta = {
        "customer_name": session.get("customer_name"),
        "rating": session.get("rating"),
        "state": state,
    }
    
    messages = session.get("messages", [])[-8:]
    prompt_user = (
        f"Instruction: {instr}\n"
        f"Session meta: {meta}\n"
        f"Last user text: {user_text or ''}\n"
        f"Recent conversation: {[(m.get('role'), m.get('content')) for m in messages]}\n"
        "Respond with a single concise message appropriate for this step."
    )
    
    try:
        # Single LLM call that returns both plain and SSML
        result = await llm.complete_with_ssml([
            {"role": "system", "content": STATE_AGENT_STYLE},
            {"role": "user", "content": prompt_user},
        ])
        
        plain_text = result.get("plain", "").strip()
        ssml_text = result.get("ssml", "").strip()
        
        # Fallback if either is empty
        if not plain_text or not ssml_text:
            raise ValueError("Empty response from LLM")
            
        # Store both versions in session
        session["last_plain_response"] = plain_text
        session["last_ssml_response"] = ssml_text
        
        print(f"DEBUG: Single call generated - Plain: '{plain_text[:50]}...', SSML: '{ssml_text[:50]}...'")
        
    except Exception as e:
        print(f"WARNING: complete_with_ssml failed: {e}, falling back to plain text")
        
        # Fallback: use regular complete() and wrap in basic SSML
        plain_text = await llm.complete([
            {"role": "system", "content": STATE_AGENT_STYLE},
            {"role": "user", "content": prompt_user},
        ])
        plain_text = plain_text.strip()
        
        # Create basic SSML wrapper
        ssml_text = f"<speak>{plain_text}</speak>"
        
        # Store both versions in session
        session["last_plain_response"] = plain_text
        session["last_ssml_response"] = ssml_text
        
        print(f"DEBUG: Fallback used - Plain: '{plain_text[:50]}...', SSML: Basic wrapper")

    # CRITICAL: Persist session immediately after storing both responses
    if store:
        try:
            session_id = session.get("session_id") or session.get("id")
            if session_id:
                await store.set_session(session_id, session)
                print(f"DEBUG: Session saved with plain+SSML for session {session_id}")
        except Exception as e:
            print(f"WARNING: Failed to save session with responses: {e}")
    
    # Return plain text for frontend display
    return plain_text