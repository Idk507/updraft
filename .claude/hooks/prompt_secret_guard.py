"""UserPromptSubmit: stop API keys and private keys from being pasted into the conversation (INV-9)."""

from __future__ import annotations

from _common import block, first_match, read_input

SECRETS = [
    (r"\bnvapi-[A-Za-z0-9_\-]{20,}", "an NVIDIA API key"),
    (r"\bsk-ant-[A-Za-z0-9_\-]{20,}", "an Anthropic API key"),
    (r"\bsk-(proj-)?[A-Za-z0-9_\-]{20,}", "an OpenAI API key"),
    (r"\bAIza[0-9A-Za-z_\-]{35}\b", "a Google API key"),
    (r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}", "a GitHub token"),
    (r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----", "a private key"),
    (r"\bxox[abpr]-[A-Za-z0-9\-]{10,}", "a Slack token"),
]


def main() -> None:
    data = read_input()
    prompt = str(data.get("prompt", ""))
    found = first_match(SECRETS, prompt)
    if found:
        block(
            f"Your message looks like it contains {found}. It was not sent. Store keys in Windows Credential "
            "Manager or a local .env (never committed) and refer to them by name instead."
        )


if __name__ == "__main__":
    main()
