"""HTTP budgets for direct Ollama and the optional local coordination gateway."""

import urllib.parse


def request_settings(base_url, inference_seconds, caller):
    url = urllib.parse.urlsplit(base_url)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if url.hostname in {"localhost", "127.0.0.1"} and url.port == 11435:
        route = "commentary" if caller == "market-commentary" else "news"
        endpoint = f"{url.scheme}://{url.netloc}/{route}/api/chat"
        headers.update({"X-LLM-Queue-Seconds": "120",
                        "X-LLM-Inference-Seconds": str(inference_seconds)})
        return endpoint, headers, inference_seconds + 125
    return f"{base_url.rstrip('/')}/api/chat", headers, inference_seconds
