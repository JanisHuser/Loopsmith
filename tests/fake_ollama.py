"""Fake Ollama: tags / ps / streaming pull / delete, plus the OpenAI-compatible /v1 endpoints (forwarded to the mock LLM)."""
import json
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

app = FastAPI()
MODELS = {"gpt-oss:20b": {"size": 13_800_000_000, "params": "20.9B", "quant": "MXFP4"}}


@app.get("/api/tags")
def tags():
    return {"models": [{"name": n, "size": m["size"], "details": {"parameter_size": m["params"],
                                                                   "quantization_level": m["quant"]}} for n, m in MODELS.items()]}


@app.get("/api/ps")
def ps():
    return {"models": [{"name": "gpt-oss:20b"}]}


@app.post("/api/pull")
async def pull(req: Request):
    name = (await req.json())["model"]

    def gen():
        yield json.dumps({"status": "pulling manifest"}) + "\n"
        total = 500
        for done in range(0, total + 1, 50):
            time.sleep(0.3)
            yield json.dumps({"status": "pulling abc123", "total": total, "completed": done}) + "\n"
        MODELS[name] = {"size": 18_600_000_000, "params": "30.5B", "quant": "Q4_K_M"}
        yield json.dumps({"status": "success"}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@app.delete("/api/delete")
async def delete(req: Request):
    MODELS.pop((await req.json())["model"], None)
    return {}


@app.post("/api/create")
async def create(req: Request):
    b = await req.json()
    assert b["parameters"]["num_ctx"] >= 32768 and not b.get("stream", True)
    MODELS[b["model"]] = {**MODELS[b["from"]], "ctx": b["parameters"]["num_ctx"]}
    return {"status": "success"}


@app.get("/v1/models")
def v1_models():
    return {"data": [{"id": n} for n in MODELS]}


@app.post("/v1/chat/completions")
async def v1_chat(req: Request):
    r = httpx.post("http://127.0.0.1:8081/v1/chat/completions", json=await req.json(), timeout=60)
    return r.json()
