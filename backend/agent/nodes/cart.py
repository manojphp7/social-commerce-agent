"""Cart: every product the customer finished choosing (size/colour done).

The bill is always built here from real DB prices, never by the LLM.
"""

from agent.nodes.messages import money, norm_lang


def is_complete(product, size, color) -> bool:
    if not product:
        return False
    if product.get("sizes") and not size:
        return False
    if product.get("colors") and not color:
        return False
    return True


def make_item(product: dict, size, color, qty) -> dict:
    return {
        "id": product["id"],
        "name": product["name"],
        "size": size,
        "color": color,
        "qty": max(1, int(qty or 1)),
        "price": float(product["price"]),
    }


def _same(a: dict, b: dict) -> bool:
    return (a["id"], a.get("size"), a.get("color")) == (b["id"], b.get("size"), b.get("color"))


def current_item(state) -> dict | None:
    """The product on screen, if the customer already chose its size/colour."""
    product = state.get("product")
    size, color = state.get("selected_size"), state.get("selected_color")
    if is_complete(product, size, color):
        return make_item(product, size, color, state.get("quantity"))
    return None


def push_current(state) -> dict:
    """State update that saves the finished selection into the cart."""
    item = current_item(state)
    if not item:
        return {}
    cart = list(state.get("cart") or [])
    if any(_same(i, item) for i in cart):
        return {}
    cart.append(item)
    return {"cart": cart}


def with_item(cart: list[dict], item: dict | None) -> list[dict]:
    items = list(cart or [])
    if item and not any(_same(i, item) for i in items):
        items.append(item)
    return items


def total(items: list[dict]) -> float:
    return sum(i["price"] * i["qty"] for i in items)


def lines(items: list[dict], language) -> str:
    size_label = "साइज़" if norm_lang(language) == "hindi" else "Size"
    out = []
    for n, item in enumerate(items, start=1):
        parts = []
        if item.get("size"):
            parts.append(f"{size_label} {item['size']}")
        if item.get("color"):
            parts.append(item["color"])
        line = f"{n}. {item['name']}"
        if parts:
            line += f" ({', '.join(parts)})"
        if item["qty"] > 1:
            line += f" x{item['qty']}"
        line += f" - ₹{money(item['price'] * item['qty'])}"
        out.append(line)
    return "\n".join(out)
