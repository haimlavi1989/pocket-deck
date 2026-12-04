import os

from dotenv import load_dotenv

load_dotenv()

PROMPTS: dict[str, str] = {
    "polish": (
        "Rewrite the following text into clear, natural, professional English. "
        "Preserve the original meaning and tone. Return ONLY the rewritten text:\n\n"
    ),
    "translate": (
        "Detect if the text is primarily Hebrew or English. "
        "If Hebrew, translate it into natural, fluent English. "
        "If English (or another language), translate it into natural, fluent Hebrew. "
        "Return ONLY the translated text:\n\n"
    ),
    "explain": (
        "Analyze the following code snippet or error message. "
        "Explain the root cause and provide the exact fix concisely in Hebrew "
        "(keep code identifiers in English):\n\n"
    ),
}


def process_clipboard_text(mode: str, text: str) -> str:
    if mode not in PROMPTS:
        raise ValueError(f"Unsupported AI mode: {mode}")

    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Clipboard is empty")

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY in .env file")

    from google import genai

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=f"{PROMPTS[mode]}{cleaned[:12000]}",
    )
    result = (response.text or "").strip()
    if not result:
        raise RuntimeError("Empty response from AI model")
    return result