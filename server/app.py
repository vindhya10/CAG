#app.py:
from __future__ import annotations
import asyncio, json, uuid, os, logging, time
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
import io, wave, re, subprocess
from typing import Any
import orjson

# Google TTS imports
from google.cloud import texttospeech

from .config import get_settings
from .schemas import ClientMessage, LLMDecision
from .storage.redis_store import RedisStore
from .agent import state_machine as sm
from .agent.llm import OpenAIChat, GeminiChat
from .asr import asr_websocket
# Prompts are handled within the multi-agent helpers; no direct prompt usage here
from .agent.agents import manager_decide, state_agent_reply

settings = get_settings()
app = FastAPI(title="Carwash Feedback Agent")

logger = logging.getLogger("server")
logging.basicConfig(level=logging.INFO)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

store = RedisStore(settings.redis_url)

# Initialize Google TTS client
tts_client = None

def _init_google_tts():
    """Initialize Google Text-to-Speech client."""
    global tts_client
    try:
        # Debug logging
        creds_file = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        creds_json = os.getenv("GOOGLE_CREDENTIALS_JSON")
        
        logger.info(f"GOOGLE_APPLICATION_CREDENTIALS: {creds_file}")
        logger.info(f"GOOGLE_CREDENTIALS_JSON present: {bool(creds_json)}")
        
        # Try to initialize with credentials from environment JSON first
        if creds_json:
            import json
            from google.oauth2 import service_account
            credentials_info = json.loads(creds_json)
            credentials = service_account.Credentials.from_service_account_info(credentials_info)
            tts_client = texttospeech.TextToSpeechClient(credentials=credentials)
            logger.info("Google TTS client initialized with JSON credentials")
        elif creds_file and os.path.exists(creds_file):
            # Fallback to GOOGLE_APPLICATION_CREDENTIALS file
            tts_client = texttospeech.TextToSpeechClient()
            logger.info("Google TTS client initialized with file credentials")
        else:
            logger.error(f"No valid credentials found. File exists: {creds_file and os.path.exists(creds_file) if creds_file else False}")
            tts_client = None
    except Exception as e:
        logger.error(f"Failed to initialize Google TTS: {e}")
        import traceback
        logger.error(traceback.format_exc())
        tts_client = None

def _build_llm() -> object:
    provider = (settings.llm_provider or "auto").lower()
    if provider == "gemini":
        return GeminiChat(
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            api_base=settings.gemini_api_base,
            timeout=settings.gemini_timeout_seconds,
        )
    if provider == "openai":
        return OpenAIChat(
            api_key=settings.openai_api_key or "",
            model=settings.openai_model,
            api_base=settings.openai_api_base,
            timeout=settings.openai_timeout_seconds,
        )
    # auto: prefer Gemini if key present, else OpenAI
    if settings.gemini_api_key:
        logger.info("LLM provider: gemini (auto)")
        return GeminiChat(
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            api_base=settings.gemini_api_base,
            timeout=settings.gemini_timeout_seconds,
        )
    logger.info("LLM provider: openai (auto)")
    return OpenAIChat(
        api_key=settings.openai_api_key or "",
        model=settings.openai_model,
        api_base=settings.openai_api_base,
        timeout=settings.openai_timeout_seconds,
    )

llm = _build_llm()

@app.on_event("startup")
async def startup_event():
    """Initialize Google TTS on startup with timeout protection."""
    logger.info("FastAPI application starting...")
    
    if settings.tts_enabled:
        try:
            # Add timeout to prevent startup hanging
            await asyncio.wait_for(
                asyncio.to_thread(_init_google_tts), 
                timeout=30.0  # 30 second timeout
            )
            logger.info("TTS initialized successfully")
        except asyncio.TimeoutError:
            logger.error("TTS initialization timed out - continuing without TTS")
            global tts_client
            tts_client = None
        except Exception as e:
            logger.error(f"TTS initialization failed: {e} - continuing without TTS")
            tts_client = None

@app.get("/health")
async def health():
    ok = await store.ping()
    return JSONResponse({"ok": ok})

def json_dumps(obj: Any) -> str:
    return orjson.dumps(obj).decode("utf-8")

async def send(ws: WebSocket, payload: dict[str, Any]):
    await ws.send_text(json_dumps(payload))

## Removed: llm_decide_next and stateful/legacy flows (we use multi‑agent orchestration only)

@app.websocket("/ws/feedback")
async def ws_feedback(
    ws: WebSocket,
    session_id: str | None = Query(default=None),
    customer_id: str | None = Query(default=None),
    customer_name: str | None = Query(default=None),
):
    await ws.accept()
    sid = session_id or str(uuid.uuid4())
    session = await store.get_session(sid) or {
        "state": sm.States.NONE,
        "messages": [],
        "customer_id": customer_id,
        "customer_name": customer_name,
        "rating": None,
        "session_id": sid,  # Store session_id in the session object
    }
    await send(ws, {"type": "state", "state": session["state"], "session_id": sid})

    # AGENT SENDS FIRST MESSAGE - This should happen immediately when state is NONE
    if settings.llm_multi_agent_enabled and session.get("state") == sm.States.NONE:
        # Multi-agent: manager picks initial state, state agent crafts the first line
        decision = await manager_decide(llm, session, user_text=None)
        if decision.rating is not None:
            session["rating"] = decision.rating
        session["state"] = decision.state or session.get("state") or sm.States.INIT
        
        # Pass store and let state_agent_reply handle session persistence
        reply = await state_agent_reply(llm, session["state"], session, user_text=None, store=store)
        session["messages"].append({"role": "assistant", "content": reply})
        
        # Session was already saved by state_agent_reply, but save again to be safe
        await store.set_session(sid, session)
        
        # Send plain text only to frontend (SSML stays in session for TTS)
        await send(ws, {"type": "bot_text", "text": reply})
        await send(ws, {"type": "state", "state": session["state"]})

    # Main receive loop - handles user messages
    try:
        while True:
            raw = await ws.receive_text()
            
            # Parse the message first
            try:
                msg = ClientMessage.model_validate_json(raw)
            except Exception as e:
                await send(ws, {"type": "error", "text": "Invalid message"})
                continue

            # Extract user text early to avoid scoping issues
            user_text = getattr(msg, 'text', None) or ""

            event = {"type": "ws_message", "session_id": sid}
            event.update({k: v for k, v in msg.model_dump().items() if v is not None})
            await store.append_event(event)

            # Deduplicate rapid duplicate inputs (voice + typed overlap, or quick repeats)
            now_ms = int(time.time() * 1000)
            if msg.type == "user_text":
                tnorm = user_text.strip().lower()
                last_t = (session.get("last_user_text") or "")
                last_at = int(session.get("last_user_at") or 0)
                if tnorm and tnorm == last_t and (now_ms - last_at) < 5000:
                    # Skip duplicate user message
                    continue
                session["last_user_text"] = tnorm
                session["last_user_at"] = now_ms
                await store.set_session(sid, session)
            elif msg.type == "rating":
                v = getattr(msg, 'value', None)
                last_v = session.get("last_rating_value")
                last_r_at = int(session.get("last_rating_at") or 0)
                if v is not None and v == last_v and (now_ms - last_r_at) < 5000:
                    # Skip duplicate rating
                    continue
                session["last_rating_value"] = v
                session["last_rating_at"] = now_ms
                await store.set_session(sid, session)

            # Multi-agent path - handles user input
            if settings.llm_multi_agent_enabled:
                session["messages"].append({"role": "user", "content": user_text})
                # Manager picks next state and any actions
                decision = await manager_decide(llm, session, user_text)
                if decision.rating is not None:
                    session["rating"] = decision.rating
                if decision.state:
                    session["state"] = decision.state
                    await send(ws, {"type": "state", "state": session["state"]})
                
                # Handle actions
                if decision.action == "create_ticket":
                    ticket_id = await store.create_ticket(
                        sid,
                        {
                            "customer_id": session.get("customer_id", ""),
                            "rating": session.get("rating"),
                            "notes": decision.ticket_notes or user_text,
                        },
                    )
                    session["state"] = decision.state or sm.States.END
                    await store.set_session(sid, session)
                    # State agent can produce a closing confirmation
                    summary = await state_agent_reply(llm, "END", session, user_text, store=store)
                    await send(ws, {"type": "end", "summary": summary, "ticket_id": ticket_id})
                    break
                    
                if decision.action == "escalate_manager" or decision.end:
                    session["state"] = decision.state or sm.States.END
                    await store.set_session(sid, session)
                    summary = await state_agent_reply(llm, "END", session, user_text, store=store)
                    await send(ws, {"type": "end", "summary": summary})
                    break
                
                # Otherwise, state agent crafts reply for the decided state
                reply = await state_agent_reply(llm, session.get("state") or sm.States.INIT, session, user_text, store=store)
                session["messages"].append({"role": "assistant", "content": reply})
                
                # Session was already saved by state_agent_reply, but save again to be safe  
                await store.set_session(sid, session)
                
                # Send plain text only to frontend (SSML stays in session for TTS)
                await send(ws, {"type": "bot_text", "text": reply})
                continue

    except WebSocketDisconnect:
        await store.set_session(sid, session)

@app.websocket("/ws/asr")
async def ws_asr(ws: WebSocket):
    """WebSocket endpoint for live ASR (webm/opus → PCM via ffmpeg → faster-whisper)."""
    await asr_websocket(ws)

def _normalize_text_for_matching(text: str) -> str:
    """Normalize text for fuzzy matching - remove extra spaces, punctuation variations."""
    if not text:
        return ""
    # Remove extra whitespace and normalize punctuation
    normalized = re.sub(r'\s+', ' ', text.strip())
    normalized = normalized.replace('"', '"').replace('"', '"')  # Normalize quotes
    normalized = normalized.replace(''', "'").replace(''', "'")  # Normalize apostrophes
    normalized = normalized.replace('—', '-').replace('–', '-')  # Normalize dashes
    return normalized.lower()

def _extract_text_from_ssml(ssml: str) -> str:
    """Extract plain text content from SSML for matching."""
    if not ssml:
        return ""
    # Remove SSML tags to get the plain text content
    text = re.sub(r'<[^>]+>', '', ssml)
    text = re.sub(r'\s+', ' ', text.strip())
    return text

@app.get("/tts")
async def tts(text: str, voice: str | None = None, speed: float | None = 1.0, session_id: str | None = None):
    """Optimized TTS with direct SSML from session - no additional LLM calls."""
    if not settings.tts_enabled:
        return JSONResponse({"error": "tts_disabled"}, status_code=503)
    
    if tts_client is None:
        return JSONResponse({"error": "tts_unavailable", "detail": "Google TTS not initialized"}, status_code=502)
    
    logger.info(f"=== TTS REQUEST START ===")
    logger.info(f"TTS endpoint received text: '{text[:100]}...' (length: {len(text)})")
    logger.info(f"Session ID provided: {session_id}")
    
    # Start with the requested text
    text_to_synthesize = text.strip()
    ssml_found = False
    
    # Try to get SSML version from session
    if session_id:
        try:
            session = await store.get_session(session_id)
            logger.info(f"Session retrieved: {session is not None}")
            
            if session:
                stored_ssml = session.get("last_ssml_response", "")
                stored_plain = session.get("last_plain_response", "")
                
                logger.info(f"Stored SSML present: {bool(stored_ssml)} (length: {len(stored_ssml) if stored_ssml else 0})")
                logger.info(f"Stored plain present: {bool(stored_plain)} (length: {len(stored_plain) if stored_plain else 0})")
                
                if stored_ssml and stored_plain:
                    # Normalize texts for comparison
                    incoming_normalized = _normalize_text_for_matching(text)
                    stored_normalized = _normalize_text_for_matching(stored_plain)
                    ssml_text_normalized = _normalize_text_for_matching(_extract_text_from_ssml(stored_ssml))
                    
                    logger.info(f"=== TEXT MATCHING DEBUG ===")
                    logger.info(f"Incoming normalized: '{incoming_normalized}'")
                    logger.info(f"Stored plain normalized: '{stored_normalized}'")
                    
                    # Check for exact or close matches
                    exact_match = incoming_normalized == stored_normalized
                    contains_match = incoming_normalized in stored_normalized or stored_normalized in incoming_normalized
                    ssml_match = incoming_normalized == ssml_text_normalized
                    
                    # Use higher threshold for SSML matching since we have both versions available
                    similarity_threshold = 0.8
                    is_similar = (
                        len(incoming_normalized) > len(stored_normalized) * similarity_threshold and
                        incoming_normalized in stored_normalized
                    ) or (
                        len(stored_normalized) > len(incoming_normalized) * similarity_threshold and
                        stored_normalized in incoming_normalized
                    )
                    
                    if exact_match or ssml_match or is_similar:
                        # Use the stored SSML version
                        text_to_synthesize = stored_ssml
                        ssml_found = True
                        logger.info("✅ MATCH FOUND! Using stored SSML version")
                    else:
                        logger.info("❌ No match found, using plain text with basic SSML wrap")
                        # Wrap plain text in basic SSML
                        text_to_synthesize = f"<speak>{text}</speak>"
                        
        except Exception as e:
            logger.warning(f"Could not retrieve session for SSML lookup: {e}")
    
    # If no session or SSML found, wrap in basic SSML tags
    if not ssml_found and not text_to_synthesize.startswith('<speak>'):
        text_to_synthesize = f"<speak>{text_to_synthesize}</speak>"
    
    # Log final synthesis decision
    is_ssml = (text_to_synthesize.startswith('<speak>') and text_to_synthesize.endswith('</speak>')) or '<prosody' in text_to_synthesize or '<break' in text_to_synthesize
    logger.info(f"=== SYNTHESIS DECISION ===")
    logger.info(f"SSML found from session: {ssml_found}")
    logger.info(f"SSML detected: {is_ssml}")
    logger.info(f"Final text length: {len(text_to_synthesize)}")
    
    # Synthesis function remains the same
    def _synthesize_google_tts(text_content: str, voice_name: str | None = None) -> bytes:
        """Enhanced synthesis function with better SSML detection and debugging."""
        try:
            # Clean and normalize input
            text_content = text_content.strip()
            
            # Enhanced SSML detection
            is_ssml_synthesis = (
                text_content.startswith('<speak>') and 
                text_content.endswith('</speak>')
            ) or '<prosody' in text_content or '<break' in text_content or '<emphasis' in text_content
            
            # Debug logging
            logger.info(f"=== GOOGLE TTS SYNTHESIS ===")
            logger.info(f"Input length: {len(text_content)}")
            logger.info(f"SSML detected in synthesis: {is_ssml_synthesis}")
            logger.info(f"First 200 chars: '{text_content[:200]}...'")
            
            # Set up synthesis input with explicit SSML handling
            if is_ssml_synthesis:
                logger.info("✅ Using SSML synthesis input")
                synthesis_input = texttospeech.SynthesisInput(ssml=text_content)
            else:
                logger.info("📝 Using plain text synthesis input")
                synthesis_input = texttospeech.SynthesisInput(text=text_content)

            # Voice configuration
            voice_config = texttospeech.VoiceSelectionParams(
                language_code=settings.google_tts_language_code,
                name=voice_name or settings.google_tts_voice_name,
                ssml_gender=getattr(texttospeech.SsmlVoiceGender, settings.google_tts_gender.upper())
            )

            # Audio configuration - ensure SSML-compatible settings
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.LINEAR16,
                sample_rate_hertz=settings.google_tts_sample_rate,
                speaking_rate=settings.google_tts_speaking_rate,  
                pitch=settings.google_tts_pitch,                  
                volume_gain_db=settings.google_tts_volume_gain_db, 
                effects_profile_id=[settings.google_tts_effects_profile_id]
            )

            # Perform synthesis with error handling
            try:
                logger.info("Calling Google TTS API...")
                response = tts_client.synthesize_speech(
                    input=synthesis_input,
                    voice=voice_config,
                    audio_config=audio_config
                )
                logger.info(f"✅ TTS synthesis successful, audio length: {len(response.audio_content)} bytes")
                return response.audio_content
            except Exception as synthesis_error:
                logger.error(f"❌ TTS synthesis failed: {synthesis_error}")
                
                # Fallback: try as plain text if SSML fails
                if is_ssml_synthesis:
                    logger.info("🔄 Attempting fallback to plain text...")
                    # Strip SSML tags for plain text fallback
                    plain_text = re.sub(r'<[^>]+>', '', text_content)
                    plain_text = re.sub(r'\s+', ' ', plain_text).strip()
                    
                    if plain_text:
                        logger.info(f"Fallback text: '{plain_text[:100]}...'")
                        fallback_input = texttospeech.SynthesisInput(text=plain_text)
                        response = tts_client.synthesize_speech(
                            input=fallback_input,
                            voice=voice_config,
                            audio_config=audio_config
                        )
                        logger.info("✅ Fallback synthesis successful")
                        return response.audio_content
                
                raise synthesis_error
                
        except Exception as e:
            logger.error(f"❌ Google TTS synthesis error: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return b""

    def _convert_to_wav(audio_data: bytes) -> bytes:
        """Convert Google TTS output (LINEAR16) to WAV format."""
        try:
            buffer = io.BytesIO()
            
            with wave.open(buffer, 'wb') as wav_file:
                wav_file.setnchannels(1)  # Mono
                wav_file.setsampwidth(2)  # 16-bit
                wav_file.setframerate(settings.google_tts_sample_rate)
                wav_file.writeframes(audio_data)
            
            buffer.seek(0)
            return buffer.read()
        except Exception as e:
            logger.error(f"WAV conversion error: {e}")
            return audio_data  # Return raw data as fallback

    def _split_text_smart(text_content: str, limit: int = 4500) -> list[str]:
        """Smart text splitting that preserves SSML structure and handles sentence boundaries."""
        text_content = (text_content or "").strip()
        if not text_content:
            return []
        if len(text_content) <= limit:
            return [text_content]
            
        # Check if it's SSML
        is_ssml = text_content.startswith('<speak>')
        
        if is_ssml:
            # For SSML content, extract and split the inner text while preserving structure
            content_match = re.search(r'<speak>(.*?)</speak>', text_content, re.DOTALL)
            if content_match:
                inner_content = content_match.group(1).strip()
                
                # Extract any prosody wrapper
                prosody_match = re.search(r'<prosody([^>]*)>(.*?)</prosody>', inner_content, re.DOTALL)
                if prosody_match:
                    prosody_attrs = prosody_match.group(1)
                    text_to_split = prosody_match.group(2).strip()
                    has_prosody = True
                else:
                    prosody_attrs = ""
                    text_to_split = inner_content
                    has_prosody = False
                
                # Split by sentences, preserving other SSML tags
                sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z])', text_to_split)
                chunks = []
                current_chunk = ""
                
                ssml_overhead = len('<speak></speak>') + (len(f'<prosody{prosody_attrs}></prosody>') if has_prosody else 0)
                
                for sentence in sentences:
                    sentence = sentence.strip()
                    if not sentence:
                        continue
                        
                    if len(current_chunk) + 1 + len(sentence) + ssml_overhead <= limit:
                        current_chunk = f"{current_chunk} {sentence}".strip()
                    else:
                        if current_chunk:
                            if has_prosody:
                                wrapped = f'<speak><prosody{prosody_attrs}>{current_chunk}</prosody></speak>'
                            else:
                                wrapped = f'<speak>{current_chunk}</speak>'
                            chunks.append(wrapped)
                        current_chunk = sentence
                
                if current_chunk:
                    if has_prosody:
                        wrapped = f'<speak><prosody{prosody_attrs}>{current_chunk}</prosody></speak>'
                    else:
                        wrapped = f'<speak>{current_chunk}</speak>'
                    chunks.append(wrapped)
                
                return chunks
        
        # Plain text splitting - improved sentence boundary detection
        parts = re.split(r"(?<=[.!?])\s+", text_content)
        chunks: list[str] = []
        buf = ""
        
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if len(buf) + 1 + len(p) <= limit:
                buf = (f"{buf} {p}").strip()
            else:
                if buf:
                    chunks.append(buf)
                if len(p) <= limit:
                    buf = p
                else:
                    # Hard wrap by words
                    words = p.split()
                    wbuf = []
                    
                    for w in words:
                        test_len = len(" ".join(wbuf + [w]))
                        if test_len > limit and wbuf:
                            chunks.append(" ".join(wbuf))
                            wbuf = [w]
                        else:
                            wbuf.append(w)
                    
                    if wbuf:
                        buf = " ".join(wbuf)
                    else:
                        buf = ""
        
        if buf:
            chunks.append(buf)
        return chunks

    def _concat_wavs(wavs: list[bytes]) -> bytes:
        """Combine multiple WAV files into a single WAV stream."""
        if not wavs:
            return b""
            
        params = None
        frames: list[bytes] = []
        
        for wav_data in wavs:
            if not wav_data:
                continue
            try:
                with wave.open(io.BytesIO(wav_data), 'rb') as r:
                    if params is None:
                        params = r.getparams()
                    frames.append(r.readframes(r.getnframes()))
            except Exception as e:
                logger.error(f"Error processing WAV segment: {e}")
                continue
                
        if not params or not frames:
            return b""
            
        out = io.BytesIO()
        with wave.open(out, 'wb') as w:
            w.setnchannels(params.nchannels)
            w.setsampwidth(params.sampwidth)
            w.setframerate(params.framerate)
            for f in frames:
                w.writeframes(f)
        return out.getvalue()

    try:
        if not text_to_synthesize:
            return JSONResponse({"error": "bad_request", "detail": "empty_text"}, status_code=400)

        # Split text into manageable chunks (SSML-aware)
        chunks = _split_text_smart(text_to_synthesize)
        if not chunks:
            return JSONResponse({"error": "bad_request", "detail": "empty_chunks"}, status_code=400)

        logger.info(f"Split into {len(chunks)} chunks for synthesis")
        wav_segs: list[bytes] = []

        for i, chunk in enumerate(chunks):
            try:
                logger.info(f"Synthesizing chunk {i+1}/{len(chunks)}: '{chunk[:50]}...'")
                # Synthesize audio (handles both plain text and SSML)
                audio_data = await asyncio.to_thread(_synthesize_google_tts, chunk, voice)
                if audio_data:
                    # Convert to WAV format
                    wav_data = _convert_to_wav(audio_data)
                    if wav_data:
                        wav_segs.append(wav_data)
                        logger.info(f"Chunk {i+1} synthesis successful")
                    else:
                        logger.warning(f"Chunk {i+1} WAV conversion failed")
                else:
                    logger.warning(f"Chunk {i+1} synthesis returned no audio")
            except Exception as e:
                logger.error(f"Chunk {i+1} synthesis failed: {e}")
                continue

        if wav_segs:
            if len(wav_segs) == 1:
                # Single segment, return directly
                logger.info(f"Returning single audio segment ({len(wav_segs[0])} bytes)")
                return Response(wav_segs[0], media_type="audio/wav", headers={"Accept-Ranges": "bytes"})
            else:
                # Multiple segments, concatenate
                combined = _concat_wavs(wav_segs)
                if combined:
                    logger.info(f"Returning concatenated audio ({len(combined)} bytes)")
                    return Response(combined, media_type="audio/wav", headers={"Accept-Ranges": "bytes"})

        return JSONResponse({"error": "tts_unavailable", "detail": "no_audio_generated"}, status_code=502)
        
    except Exception as e:
        logger.error(f"TTS endpoint error: {e}")
        return JSONResponse({"error": "tts_unavailable", "detail": str(e)}, status_code=502)

@app.get("/tts/info")
async def tts_info():
    """Returns basic TTS configuration information."""
    return JSONResponse({
        "enabled": settings.tts_enabled,
        "provider": "google",
        "language_code": settings.google_tts_language_code,
        "voice_name": settings.google_tts_voice_name,
        "gender": settings.google_tts_gender,
        "sample_rate": settings.google_tts_sample_rate,
        "client_initialized": tts_client is not None,
        "ssml_enhancement": "LLM-powered with smart session lookup"
    })

@app.get("/tts/voices")
async def tts_voices():
    """Returns available voices from Google TTS."""
    if tts_client is None:
        return JSONResponse({"error": "tts_unavailable"}, status_code=502)
    
    try:
        # List available voices
        voices_response = await asyncio.to_thread(tts_client.list_voices)
        
        voices = []
        for voice in voices_response.voices:
            voices.append({
                "name": voice.name,
                "language_codes": list(voice.language_codes),
                "gender": voice.ssml_gender.name,
                "natural_sample_rate_hertz": voice.natural_sample_rate_hertz
            })
        
        return JSONResponse({
            "provider": "google",
            "default_language": settings.google_tts_language_code,
            "default_voice": settings.google_tts_voice_name,
            "voices": voices,
        })
    except Exception as e:
        logger.error(f"Error listing voices: {e}")
        return JSONResponse({"error": "failed_to_list_voices", "detail": str(e)}, status_code=500)