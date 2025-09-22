from __future__ import annotations
from typing import Any, Dict
import re

class States:
    # New multi-step conversation states
    NONE = "NONE"
    INIT = "INIT"  # ask if it's a good time to talk (step 1)
    INTRO = "INTRO"  # introduce self + 15s context; ask consent (step 1.1)
    ASK_RATING = "ASK_RATING"  # ask for 1-5 rating (step 1.2)
    HANDLE_RATING = "HANDLE_RATING"  # acknowledge and branch (step 1.3)
    ASK_ISSUE = "ASK_ISSUE"  # ask what disappointed (for low rating)
    OFFER = "OFFER"  # present options (step 1.4)
    MORE_OFFER = "MORE_OFFER"  # additional options if asked (step 1.5)
    NEGOTIATE = "NEGOTIATE"  # handle other asks + offer extra 5% (step 1.6)
    END = "END"  # wrap up (step 1.7 / step 2)

NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "1": 1, "2": 2, "3": 3, "4": 4, "5": 5
}

# # Basic NLP helpers
# def is_yes(text: str | None) -> bool:
#     if not text:
#         return False
#     t = text.strip().lower()
#     return any(w in t for w in ["yes", "yeah", "yep", "sure", "ok", "okay", "go ahead", "proceed", "alright"]) and not is_no(text)
#
# def is_no(text: str | None) -> bool:
#     if not text:
#         return False
#     t = text.strip().lower()
#     return any(w in t for w in ["no", "nope", "not now", "later", "busy", "can't", "cannot", "don't", "stop"]) and not any(w in t for w in ["not a problem", "no worries"])  # crude
#
# def wants_more_options(text: str | None) -> bool:
#     if not text:
#         return False
#     t = text.strip().lower()
#     return any(w in t for w in ["more", "another", "else", "anything better", "other option", "something else"])
#
# def detect_offer_choice(text: str | None) -> str | None:
#     if not text:
#         return None
#     t = text.strip().lower()
#     # Map keywords to offers
#     if any(w in t for w in ["reinspect", "reinspection", "clean", "cleaning", "home", "office", "rewash", "free wash"]):
#         return "reinspection_cleaning"
#     if "priority" in t or "no wait" in t or "head technician" in t or "direct supervision" in t:
#         return "priority_service"
#     if any(w in t for w in ["senior", "technician", "senior tech", "expert"]):
#         return "senior_technician"
#     if any(w in t for w in ["premium", "carwash", "interior"]):
#         return "premium_carwash"
#     if "discount" in t or "10%" in t or "ten percent" in t:
#         return "discount_10"
#     if any(w in t for w in ["yes", "book", "confirm", "go ahead", "schedule", "proceed", "ok", "okay"]):
#         return "accept"
#     return None
#
# def parse_rating(text: str | None, value: int | None) -> int | None:
#     if value is not None and 1 <= value <= 5:
#         return int(value)
#     if not text:
#         return None
#     t = text.strip().lower()
#     m = re.search(r"(\b[1-5]\b)\s*(?:/\s*5|\s*out of\s*5)?", t)
#     if m:
#         v = int(m.group(1))
#         if 1 <= v <= 5:
#             return v
#     for w, n in NUM_WORDS.items():
#         if re.search(rf"\b{re.escape(w)}\b", t):
#             return n
#     return None
#
# def initial_bot_text(customer_name: str | None = None) -> str:
#     # Step 1: casual intro + ask if it's a good time
#     if customer_name:
#         return (f"Hi {customer_name}, this is Neeraj Verma from SparkleWash. Is now a good time for a quick chat?")
#     return ("Hi, this is Neeraj Verma from SparkleWash. Is now a good time for a quick chat?")
#
# def intro_consent_text(agent_name: str | None, customer_name: str | None = None) -> str:
#     # Step 1.1: casual re-intro + 15s consent
#     intro_name = agent_name or "Neeraj Verma from SparkleWash"
#     if customer_name:
#         return (f"Thanks, {customer_name}. I'm {intro_name}. This will take about 15 seconds—may I proceed?")
#     return (f"Thanks. I'm {intro_name}. This will take about 15 seconds—may I proceed?")
#
# def thanks_text(rating: int) -> str:
#     if rating >= 4:
#         return "Lovely—thanks for the high rating! We appreciate your time."
#     return "Thanks for the feedback."
#
# def apology_text() -> str:
#     return ("I'm really sorry it wasn't up to the mark. "
#             "I'd like to make it right—may I arrange a free rewash or a call-back?")
#
# def followup_for_low(rating: int) -> str:
#     if rating == 1:
#         return "I'll escalate this right away and have a manager call you back today."
#     return "I can offer a free rewash at your convenience—shall I book it?"
#
# def branch_message(rating: int) -> Dict[str, Any]:
#     if rating >= 4:
#         # High rating path: request a quick review
#         return {"type": "bot_text", "text": f"{thanks_text(rating)} Would you like to leave a quick review?"}
#     else:
#         # Low/medium rating path: apologize and ask what disappointed
#         return {"type": "bot_text", "text": ("Thank you for being honest. I'm sorry it wasn't up to the mark. "
#                                              "Could you share what disappointed you, so I can fix it?")}
#
# def offer_options_text() -> str:
#     # Step 1.4: primary options
#     return (
#         "I completely understand and I’m sorry for the trouble. I can offer you one of these right away: "
#         "1) Complimentary reinspection and cleaning of your vehicle at your home or office, free of charge; "
#         "2) 10% discount on your next service; "
#         "3) I will personally ensure our senior technician handles your vehicle. "
#         "Which would you prefer?"
#     )
#
# def more_options_text() -> str:
#     # Step 1.5: more options including premium car wash and priority service
#     return (
#         "Certainly. Additional options: Complimentary premium car wash and interior cleaning; "
#         "10% discount on next service; and Priority service (no wait time, head technician inspection, and my personal supervision). "
#         "Would any of these work for you?"
#     )
#
# def negotiate_text() -> str:
#     # Step 1.6: accommodate other asks + extra 5% discount
#     return (
#         "I hear you. We can accommodate that, and I can add an extra 5% discount as a fair resolution. Shall I book it for you?"
#     )
#
# def manager_callback_text() -> str:
#     return (
#         "No problem. I’ll book an appointment with my manager and have them call you soon. Thank you for your time."
#     )
