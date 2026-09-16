"""Streaming endpoint ke tests -- Ollama ke bina."""

import json


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """SSE text ko (event, data) ki list me todo."""
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event, data = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        events.append((event, data))
    return events


def test_ask_uses_llm(client):
    r = client.post("/ask", json={"question": "money back"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "Refunds are credited within 5 to 7 business days."
    assert len(body["sources"]) >= 1


def test_stream_event_order(client):
    r = client.post("/ask/stream", json={"question": "money back"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(r.text)
    names = [e for e, _ in events]

    assert names[0] == "sources"          # citations pehle
    assert names[-1] == "done"            # metadata aakhir me
    assert set(names[1:-1]) == {"token"}  # beech me sirf tokens


def test_stream_reassembles_to_full_answer(client):
    events = parse_sse(client.post("/ask/stream",
                                   json={"question": "money back"}).text)
    text = "".join(d["text"] for e, d in events if e == "token")
    assert text.strip() == "Refunds are credited within 5 to 7 business days."


def test_stream_sources_come_first(client):
    events = parse_sse(client.post("/ask/stream",
                                   json={"question": "money back"}).text)
    _, first = events[0]
    assert "sources" in first and len(first["sources"]) >= 1
    assert "section" in first["sources"][0]


def test_stream_done_has_latency(client):
    events = parse_sse(client.post("/ask/stream",
                                   json={"question": "money back"}).text)
    _, last = events[-1]
    assert isinstance(last["latency_ms"], int)


def test_stream_error_before_any_event(client):
    """Galti -> JSON error, khaali/adhura stream NAHI.
    Status ek hi baar milta hai, isliye stream shuru hone se pehle fail karo."""
    r = client.post("/ask/stream", json={"question": "money back",
                                         "section": "DoesNotExist"})
    assert r.status_code == 400
    assert r.headers["content-type"].startswith("application/json")
    assert "event:" not in r.text


def test_stream_validation_still_422(client):
    assert client.post("/ask/stream", json={"question": "hi"}).status_code == 422