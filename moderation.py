from openai import OpenAI


def moderate_listing(title, description, client=None):
    """Check a marketplace listing using OpenAI moderation."""
    result = _moderate_text(
        f"Title: {title}\nDescription: {description}",
        client=client,
        item_name="Listing",
    )
    if result["allowed"]:
        result["reason"] = "Listing passed moderation."
    elif result["flagged"]:
        result["reason"] = "Listing was flagged by AI moderation."
    return result


def _moderate_text(content, client=None, item_name="Content"):
    try:
        if client is None:
            client = OpenAI()

        response = client.moderations.create(
            model="omni-moderation-latest",
            input=content,
        )
        result = response.results[0]

        return {
            "allowed": not result.flagged,
            "flagged": result.flagged,
            "error": False,
            "reason": f"{item_name} passed moderation."
            if not result.flagged
            else f"This {item_name.lower()} was flagged by AI moderation.",
        }

    except Exception:
        print("Moderation service unavailable")
        return {
            "allowed": False,
            "flagged": False,
            "error": True,
            "reason": "Moderation service unavailable. Please try again.",
        }


def moderate_message(message, client=None):
    """Moderate a private chat message."""
    return _moderate_text(message, client=client, item_name="Chat message")


def moderate_post(title, content, client=None):
    """Moderate a community forum post."""
    return _moderate_text(
        f"Title: {title}\nPost: {content}",
        client=client,
        item_name="Community post",
    )

