import json

import httpx


def main():
    payload = {"model": "gemini-web", "stream": True, "input": "用三点列出 alllink 要做的事情"}

    with httpx.Client(timeout=None) as client:
        with client.stream("POST", "http://127.0.0.1:9000/v1/responses", json=payload) as resp:
            if resp.status_code >= 400:
                try:
                    print(resp.json())
                except Exception:
                    print(resp.text)
                resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                if not line.startswith("data: "):
                    continue
                data = line[len("data: ") :]
                if data == "[DONE]":
                    print("[DONE]")
                    return
                obj = json.loads(data)
                if obj.get("type") == "response.output_text.delta":
                    print(obj.get("delta", ""), end="", flush=True)


if __name__ == "__main__":
    main()
