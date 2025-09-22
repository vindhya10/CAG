from __future__ import annotations
import httpx
import json
from typing import Sequence, Dict, List, Tuple
from tenacity import retry, stop_after_attempt, wait_exponential

class OpenAIChat:
    def __init__(self, api_key: str, model: str, api_base: str, timeout: int = 30):
        self.api_key = api_key
        self.model = model
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=6))
    async def complete(self, messages: Sequence[Dict[str, str]], **kwargs) -> str:
        if not self.api_key:
            return "We are facing an error. Please try again later."

        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {"model": self.model, "messages": list(messages), "temperature": 0.7}
        payload.update(kwargs)

        url = f"{self.api_base}/chat/completions"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()

    async def complete_with_ssml(self, messages: Sequence[Dict[str, str]], **kwargs) -> Dict[str, str]:
        """Generate both plain text and SSML in a single LLM call."""
        if not self.api_key:
            fallback_text = "We are facing an error. Please try again later."
            return {
                "plain": fallback_text,
                "ssml": f"<speak>{fallback_text}</speak>"
            }

        # Add SSML instruction to the system message or create one
        enhanced_messages = list(messages)
        
        # Find system message or add one
        system_found = False
        for i, msg in enumerate(enhanced_messages):
            if msg.get("role") == "system":
                # Enhance existing system message
                original_content = msg.get("content", "")
                enhanced_content = f"""{original_content}

IMPORTANT: Return your response as JSON with this exact format:
{{
    "plain": "your conversational text here",
    "ssml": "<speak>your text with SSML tags here</speak>"
}}

For the SSML version, enhance the plain text with natural speech markup:
- Use <prosody> for rate, pitch, volume (rate="slow/medium/fast", pitch="low/medium/high", volume="soft/medium/loud")
- Use <break> for natural pauses (time="0.5s", "1s", etc.)
- Use <emphasis> for important words (level="moderate" or "strong")
- Keep it conversational and natural - don't overuse tags
- Always wrap in <speak></speak> tags
- Make sure SSML is Google Cloud TTS compliant

Return ONLY the JSON, no other text."""
                enhanced_messages[i] = {"role": "system", "content": enhanced_content}
                system_found = True
                break
        
        if not system_found:
            # Prepend system message if none exists
            system_msg = {
                "role": "system",
                "content": """Return your response as JSON with this exact format:
{
    "plain": "your conversational text here",
    "ssml": "<speak>your text with SSML tags here</speak>"
}

For the SSML version, enhance the plain text with natural speech markup:
- Use <prosody> for rate, pitch, volume (rate="slow/medium/fast", pitch="low/medium/high", volume="soft/medium/loud")
- Use <break> for natural pauses (time="0.5s", "1s", etc.)
- Use <emphasis> for important words (level="moderate" or "strong")
- Keep it conversational and natural - don't overuse tags
- Always wrap in <speak></speak> tags
- Make sure SSML is Google Cloud TTS compliant

Return ONLY the JSON, no other text."""
            }
            enhanced_messages.insert(0, system_msg)

        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {"model": self.model, "messages": enhanced_messages, "temperature": 0.3}
        payload.update(kwargs)

        url = f"{self.api_base}/chat/completions"
        
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"].strip()
                
                # Parse JSON response
                try:
                    result = json.loads(content)
                    plain_text = result.get("plain", "").strip()
                    ssml_text = result.get("ssml", "").strip()
                    
                    # Validate we have both parts
                    if not plain_text or not ssml_text:
                        raise ValueError("Missing plain or ssml in response")
                        
                    # Ensure SSML is properly wrapped
                    if not ssml_text.startswith('<speak>'):
                        ssml_text = f"<speak>{ssml_text}</speak>"
                    
                    return {"plain": plain_text, "ssml": ssml_text}
                    
                except (json.JSONDecodeError, ValueError, KeyError):
                    # Fallback: treat entire response as plain text and wrap in SSML
                    fallback_text = content or "Thank you for your time."
                    return {
                        "plain": fallback_text,
                        "ssml": f"<speak>{fallback_text}</speak>"
                    }
                    
        except Exception:
            # Final fallback
            fallback_text = "Thank you for your time. Wishing you a great day!"
            return {
                "plain": fallback_text,
                "ssml": f"<speak>{fallback_text}</speak>"
            }


class GeminiChat:
    def __init__(self, api_key: str, model: str = "gemini-1.5-flash", api_base: str = "https://generativelanguage.googleapis.com/v1beta", timeout: int = 30):
        self.api_key = api_key
        self.model = model
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout

    def _split_messages(self, messages: Sequence[Dict[str, str]]) -> Tuple[str | None, List[Dict[str, str]]]:
        sys = None
        rest: List[Dict[str, str]] = []
        for m in messages:
            role = m.get("role")
            if role == "system" and sys is None:
                sys = m.get("content", "")
                continue
            rest.append(m)
        return sys, rest

    def _to_gemini_contents(self, messages: Sequence[Dict[str, str]]) -> List[Dict]:
        contents: List[Dict] = []
        role_map = {"user": "user", "assistant": "model"}
        for m in messages:
            r = role_map.get(m.get("role"), "user")
            contents.append({
                "role": r,
                "parts": [{"text": m.get("content", "")}],
            })
        return contents

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=6))
    async def complete(self, messages: Sequence[Dict[str, str]], **kwargs) -> str:
        # Fallback text if no key present
        if not self.api_key:
            return "Thanks for sharing. Could you please rate our service from 1 to 5?"

        system_text, rest = self._split_messages(messages)
        body: Dict = {"contents": self._to_gemini_contents(rest)}

        if system_text:
            body["systemInstruction"] = {"parts": [{"text": system_text}]}

        # Basic generation config; allow kwargs to override
        gen_config = {"temperature": 0.3}
        if kwargs:
            gen_config.update(kwargs)
        body["generationConfig"] = gen_config

        url = f"{self.api_base}/models/{self.model}:generateContent?key={self.api_key}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            data = resp.json()

            # Expected path: candidates[0].content.parts[0].text
            cand = (data.get("candidates") or [{}])[0]
            content = cand.get("content") or {}
            parts = content.get("parts") or []
            text = (parts[0] or {}).get("text") if parts else None

            if not text:
                # Fallback in case schema changes
                return "Thank you for your time. Wishing you a great day!"

            return text.strip()

    async def complete_with_ssml(self, messages: Sequence[Dict[str, str]], **kwargs) -> Dict[str, str]:
        """Generate both plain text and SSML in a single LLM call."""
        if not self.api_key:
            fallback_text = "Thanks for sharing. Could you please rate our service from 1 to 5?"
            return {
                "plain": fallback_text,
                "ssml": f"<speak>{fallback_text}</speak>"
            }

        # Enhance messages with SSML instruction
        enhanced_messages = list(messages)
        system_text, rest = self._split_messages(enhanced_messages)
        
        # Enhance system instruction
        ssml_instruction = """Return your response as JSON with this exact format:
{
    "plain": "your conversational text here",
    "ssml": "<speak>your text with SSML tags here</speak>"
}

For the SSML version, enhance the plain text with natural speech markup:
- Use <prosody> for rate, pitch, volume (rate="slow/medium/fast", pitch="low/medium/high", volume="soft/medium/loud")
- Use <break> for natural pauses (time="0.5s", "1s", etc.)
- Use <emphasis> for important words (level="moderate" or "strong")
- Keep it conversational and natural - don't overuse tags
- Always wrap in <speak></speak> tags
- Make sure SSML is Google Cloud TTS compliant

Return ONLY the JSON, no other text."""

        if system_text:
            enhanced_system = f"{system_text}\n\nIMPORTANT: {ssml_instruction}"
        else:
            enhanced_system = ssml_instruction

        body: Dict = {"contents": self._to_gemini_contents(rest)}
        body["systemInstruction"] = {"parts": [{"text": enhanced_system}]}

        # Use lower temperature for more consistent JSON output
        gen_config = {"temperature": 0.2}
        if kwargs:
            gen_config.update(kwargs)
        body["generationConfig"] = gen_config

        url = f"{self.api_base}/models/{self.model}:generateContent?key={self.api_key}"
        
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=body)
                resp.raise_for_status()
                data = resp.json()

                # Expected path: candidates[0].content.parts[0].text
                cand = (data.get("candidates") or [{}])[0]
                content = cand.get("content") or {}
                parts = content.get("parts") or []
                text = (parts[0] or {}).get("text") if parts else None

                if not text:
                    raise ValueError("No response from Gemini")

                # Parse JSON response
                try:
                    result = json.loads(text.strip())
                    plain_text = result.get("plain", "").strip()
                    ssml_text = result.get("ssml", "").strip()
                    
                    # Validate we have both parts
                    if not plain_text or not ssml_text:
                        raise ValueError("Missing plain or ssml in response")
                        
                    # Ensure SSML is properly wrapped
                    if not ssml_text.startswith('<speak>'):
                        ssml_text = f"<speak>{ssml_text}</speak>"
                    
                    return {"plain": plain_text, "ssml": ssml_text}
                    
                except (json.JSONDecodeError, ValueError, KeyError):
                    # Fallback: treat entire response as plain text and wrap in SSML
                    fallback_text = text.strip() or "Thank you for your time."
                    return {
                        "plain": fallback_text,
                        "ssml": f"<speak>{fallback_text}</speak>"
                    }
                    
        except Exception:
            # Final fallback
            fallback_text = "Thank you for your time. Wishing you a great day!"
            return {
                "plain": fallback_text,
                "ssml": f"<speak>{fallback_text}</speak>"
            }