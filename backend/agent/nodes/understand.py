import json
import os
import re

from langchain_ollama import ChatOllama

from agent.state import AgentState
from agent.nodes.options import known_color_word
from agent.nodes.product import _has, load_products, tokenize
from config import LLM_MODEL


INTENTS = {
    "greeting", "how_are_you", "thanks", "product_search", "more_products",
    "ask_price", "option_answer", "other",
}

# LLM label -> graph intent
INTENT_MAP = {
    "greeting": "greeting",
    "how_are_you": "how_are_you",
    "thanks": "smalltalk",
    "product_search": "product_lookup",
    "more_products": "product_more",
    "ask_price": "product_question",
    "option_answer": "general_conversation",
    "other": "other",
}

CATALOGUE_LIMIT = 60

PROMPT = """You are the understanding step of an Instagram shop chatbot. Customers write Hindi, Hinglish or English, often with spelling mistakes.

Shop catalogue:
{catalogue}
{context}
Customer message: "{message}"

Choose the customer's intent:
- greeting: only says hello / hi
- how_are_you: asks how the bot is ("kya hal h", "kaise ho", "how are you")
- thanks: thanks, ok, acknowledgement or goodbye
- product_search: wants to see or buy some kind of product, even in vague words ("wedding ke liye kuch", "sasti chappal", "gift for wife")
- more_products: wants other / more options
- ask_price: asks the price or details of the product being discussed
- option_answer: answers the size or colour question
- other: anything else (complaint, delivery, payment, unrelated)

For product_search, put up to 10 product names that fit best in "matches", copied EXACTLY from the catalogue. Otherwise use [].
Reply with JSON only: {{"intent": "<one of the above>", "matches": ["<name>", ...]}}"""

_llm = None
_cache: dict = {}


def _get_llm():
    global _llm
    if _llm is None:
        _llm = ChatOllama(
            model=os.getenv("OLLAMA_MODEL", LLM_MODEL),
            temperature=0,
            format="json",
        )
    return _llm


def classify(message: str, products: list[dict], product: dict | None, waiting: str | None) -> dict:
    """-> {"intent": <INTENTS member>, "matches": [catalogue names]}"""
    message = (message or "").strip()
    if not message or len(message) > 200:
        return {"intent": "other", "matches": []}

    key = (message.lower(), tuple(p["id"] for p in products), product["id"] if product else None, waiting)
    if key in _cache:
        return _cache[key]

    catalogue = "\n".join(
        f"- {p['name']} ({p.get('category') or ''})"
        for p in sorted(products, key=lambda p: -p["id"])[:CATALOGUE_LIMIT]
    ) or "- (empty)"

    context = ""
    if product:
        context += f'The customer is currently looking at: {product["name"]}.\n'
    if waiting:
        context += f"The bot is waiting for the customer to choose: {waiting}.\n"

    result = {"intent": "other", "matches": []}
    try:
        raw = _get_llm().invoke(
            PROMPT.format(catalogue=catalogue, context=context, message=message.replace('"', "'"))
        ).content
        data = json.loads(raw)

        intent = str(data.get("intent", "other")).strip().lower()
        if intent not in INTENTS:
            intent = "other"

        by_name = {p["name"].lower().strip(): p["name"] for p in products}
        matches = []
        for name in data.get("matches") or []:
            real = by_name.get(str(name).lower().strip())
            if real and real not in matches:
                matches.append(real)

        result = {"intent": intent, "matches": matches[:10] if intent == "product_search" else []}
    except Exception as exc:
        print("Understand LLM failed:", exc)

    print(f"Understand LLM: {message!r} -> {result}")
    _cache[key] = result
    return result


def understand_message(state: AgentState) -> dict:
    """Graph node: refine intents the rules left open."""

    intent = state.get("intent")

    if intent not in ("general_conversation", "search_followup", "product_lookup"):
        return {"llm_matches": []}

    message = (state.get("message_text") or "").lower()
    products = load_products(state["shop_id"])

    # The keywords of a search match nothing in the catalogue
    # ("shaadi ke liye kuch dikhao"): let the LLM pick fitting products.
    if intent == "product_lookup":
        tokens = tokenize(message)
        if tokens and not any(_has(p, t) for p in products for t in tokens):
            u = classify(state.get("message_text") or "", products, state.get("product"), None)
            return {"llm_matches": u["matches"]}
        return {"llm_matches": []}

    # Cheap rule first: the message itself is a catalogue word ("saree", "kurti").
    words = tokenize(message)
    if words and any(all(_has(p, t) for t in words) for p in products):
        return {"intent": "product_lookup", "llm_matches": []}

    product = state.get("product")
    waiting = None
    if product:
        if product.get("sizes") and not state.get("selected_size"):
            waiting = "a size from " + ", ".join(product["sizes"])
        elif product.get("colors") and not state.get("selected_color"):
            waiting = "a colour from " + ", ".join(product["colors"])

    # Waiting for a colour and the customer named one: it is the answer.
    if waiting and waiting.startswith("a colour") and known_color_word(message):
        return {"llm_matches": []}

    u = classify(state.get("message_text") or "", products, product, waiting)
    new_intent = INTENT_MAP[u["intent"]]

    if intent == "search_followup":
        # A running search: only clear chit-chat leaves it.
        if new_intent in ("greeting", "how_are_you", "smalltalk"):
            return {"intent": new_intent, "llm_matches": []}
        return {"intent": "product_lookup", "llm_matches": u["matches"]}

    if new_intent == "general_conversation":
        return {"llm_matches": []}   # option answer: order node resolves it

    return {"intent": new_intent, "llm_matches": u["matches"]}
