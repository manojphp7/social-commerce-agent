import re

from agent.state import AgentState
from agent.nodes import cart as cartlib
from agent.nodes.messages import money, t
from agent.nodes.options import SIZE_ALIASES, find_color, find_size, resolve_option


CLEAN_SLATE = {
    "product": None,
    "products": [],
    "cart": [],
    "search_group": None,
    "selected_size": None,
    "selected_color": None,
    "quantity": 1,
}


def _render(language, key, items) -> str:
    return t(
        language,
        key,
        lines=cartlib.lines(items, language),
        total=money(cartlib.total(items)),
    )


def handle_order(state: AgentState) -> dict:

    language = state.get("language")
    product = state.get("product")
    cart = state.get("cart") or []
    intent = state.get("intent")

    # No product on screen: the customer may still ask for the bill of what
    # they already chose ("dono ka bill bna do", "confirm order").
    if not product:
        if cart and intent in ("show_bill", "confirm_order"):
            if intent == "confirm_order":
                return {"reply": _render(language, "order_confirmed", cart), **CLEAN_SLATE}
            return {"reply": _render(language, "bill", cart)}
        return {"reply": t(language, "need_product")}

    message = (state.get("message_text") or "").strip().lower()

    sizes = product.get("sizes") or []
    colors = product.get("colors") or []

    selected_size = state.get("selected_size")
    selected_color = state.get("selected_color")
    quantity = state.get("quantity") or 1

    detected_size = find_size(message, sizes)
    detected_color = find_color(message, colors)

    # Words the rules do not know ("sunehri", "double xl", typos): let the LLM
    # pick one of THIS product's real options, or tell us it is not available.
    unavailable = {}
    if intent in ("size_selection", "color_selection", "general_conversation", "unknown", "other"):
        if sizes and not selected_size and not detected_size:
            ignore = {detected_color.lower()} if detected_color else set()
            match, wanted = resolve_option(message, "size", sizes, ignore)
            detected_size = match
            if wanted:
                unavailable["size"] = wanted
        if colors and not selected_color and not detected_color:
            ignore = set(SIZE_ALIASES.get((detected_size or "").lower(), [])) | (
                {detected_size.lower()} if detected_size else set()
            )
            match, wanted = resolve_option(message, "colour", colors, ignore)
            detected_color = match
            if wanted:
                unavailable["colour"] = wanted

    if detected_size:
        selected_size = detected_size

    if detected_color:
        selected_color = detected_color

    quantity_match = re.search(
        r"\b(\d+)\s*(?:pieces?|pcs?|items?|units?|pair|pairs)\b", message
    )

    if quantity_match:
        quantity = max(1, int(quantity_match.group(1)))

    result = {
        "selected_size": selected_size,
        "selected_color": selected_color,
        "quantity": quantity,
    }

    # What is still missing for the product on screen?
    missing = None
    if sizes and not selected_size:
        if unavailable.get("size"):
            missing = t(language, "unavailable_size", wanted=unavailable["size"],
                        name=product["name"], options=", ".join(sizes))
        else:
            missing = t(language, "select_size", options=", ".join(sizes))
    elif colors and not selected_color:
        if unavailable.get("colour"):
            missing = t(language, "unavailable_color", wanted=unavailable["colour"],
                        name=product["name"], options=", ".join(colors))
        else:
            missing = t(language, "select_color", options=", ".join(colors))

    current = None
    if not missing:
        current = cartlib.make_item(product, selected_size, selected_color, quantity)
    items = cartlib.with_item(cart, current)

    if intent == "show_bill":
        if items:
            reply = _render(language, "bill", items)
            result["reply"] = reply + ("\n\n" + missing if missing else "")
        else:
            result["reply"] = missing or t(language, "need_product")
        return result

    if missing:
        result["reply"] = missing
        return result

    # Confirm only after an explicit customer confirmation (whole cart).
    if intent == "confirm_order":
        result["reply"] = _render(language, "order_confirmed", items)
        result.update(CLEAN_SLATE)
        return result

    result["reply"] = _render(language, "order_summary", items)
    return result
