import base64
import binascii


ALLOWED_IMAGE_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp"
}


def convert_image(url):
    if not isinstance(url, str):
        raise ValueError("Invalid image URL")

    header, separator, encoded = url.partition(",")

    if not separator or not header.startswith("data:"):
        raise ValueError("Only embedded images supported")

    media_type, separator, encoding = header[5:].partition(";")

    if (
        not separator
        or encoding != "base64"
        or media_type not in ALLOWED_IMAGE_TYPES
    ):
        raise ValueError("Unsupported image format")

    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Invalid image encoding") from None

    if not decoded:
        raise ValueError("Empty image")

    return encoded


def convert_messages(messages):
    if not isinstance(messages, list) or not messages:
        raise ValueError("Non-empty message list required")

    converted = []

    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("Invalid message")

        role = message.get("role")

        if role not in ("system", "user", "assistant"):
            raise ValueError("Unsupported message role")

        if set(message) - {"role", "content"}:
            raise ValueError("Unsupported message fields")

        content = message.get("content")

        if isinstance(content, str):
            converted.append({
                "role": role,
                "content": content
            })
            continue

        if not isinstance(content, list) or not content:
            raise ValueError("Invalid message content")

        texts = []
        images = []

        for part in content:
            if not isinstance(part, dict):
                raise ValueError("Invalid content part")

            kind = part.get("type")

            if kind == "text":
                text = part.get("text")

                if not isinstance(text, str):
                    raise ValueError("Invalid text content")

                texts.append(text)

            elif kind == "image_url":
                if role != "user":
                    raise ValueError("Unsupported image role")

                image_url = part.get("image_url")

                if not isinstance(image_url, dict):
                    raise ValueError("Invalid image object")

                images.append(
                    convert_image(image_url.get("url"))
                )

            else:
                raise ValueError("Unsupported content type")

        result = {
            "role": role,
            "content": "\n".join(texts)
        }

        if images:
            result["images"] = images

        converted.append(result)

    return converted
