import json

import httpx


def main():
    payload = {
        "model": "gemini-web",
        "stream": True,
        "messages": [{"role": "user", "content": "写一句话介绍 allink"}],
    }

    with httpx.Client(timeout=None) as client:
        with client.stream("POST", "http://127.0.0.1:9000/v1/chat/completions", json=payload) as resp:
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
                delta = obj["choices"][0]["delta"].get("content", "")
                print(delta, end="", flush=True)


if __name__ == "__main__":
    main()
