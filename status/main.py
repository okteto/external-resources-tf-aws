import asyncio
import os
import time
import boto3
import httpx
import uvicorn

from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

app = FastAPI()

SERVICES = [
    {"name": "Menu", "url": "http://menu:3000/healthz"},
    {"name": "Kitchen", "url": "http://kitchen:8000/healthz"},
    {"name": "Check", "url": "http://check:8000/healthz"},
]

SQS_QUEUE_NAME = os.getenv("QUEUE")
S3_BUCKET = os.getenv("BUCKET")


async def check_service(client: httpx.AsyncClient, name: str, url: str) -> dict:
    start = time.monotonic()
    try:
        response = await client.get(url, timeout=5.0)
        elapsed = round((time.monotonic() - start) * 1000)
        status = "healthy" if response.status_code == 200 else "degraded"
        return {"name": name, "type": "service", "status": status, "latency_ms": elapsed, "detail": f"HTTP {response.status_code}"}
    except Exception as e:
        elapsed = round((time.monotonic() - start) * 1000)
        return {"name": name, "type": "service", "status": "unhealthy", "latency_ms": elapsed, "detail": str(e)[:120]}


def check_sqs() -> dict:
    if not SQS_QUEUE_NAME:
        return {"name": "SQS Queue", "type": "aws", "status": "unknown", "detail": "QUEUE env var not set"}
    try:
        sqs = boto3.client("sqs")
        queue_url = sqs.get_queue_url(QueueName=SQS_QUEUE_NAME)["QueueUrl"]
        attrs = sqs.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        visible = attrs.get("ApproximateNumberOfMessages", "?")
        in_flight = attrs.get("ApproximateNumberOfMessagesNotVisible", "?")
        return {
            "name": "SQS Queue",
            "type": "aws",
            "status": "healthy",
            "detail": f"{visible} queued, {in_flight} in-flight",
        }
    except ClientError as e:
        return {"name": "SQS Queue", "type": "aws", "status": "unhealthy", "detail": str(e)[:120]}


def check_s3() -> dict:
    if not S3_BUCKET:
        return {"name": "S3 Bucket", "type": "aws", "status": "unknown", "detail": "BUCKET env var not set"}
    try:
        s3 = boto3.client("s3")
        s3.head_bucket(Bucket=S3_BUCKET)
        return {"name": "S3 Bucket", "type": "aws", "status": "healthy", "detail": S3_BUCKET}
    except ClientError as e:
        code = e.response["Error"]["Code"]
        return {"name": "S3 Bucket", "type": "aws", "status": "unhealthy", "detail": f"Error {code}: {S3_BUCKET}"}


@app.get("/healthz")
async def healthz():
    return {"status": "healthy", "hostname": os.uname().nodename}


@app.get("/status")
async def get_status():
    async with httpx.AsyncClient() as client:
        service_results = await asyncio.gather(
            *[check_service(client, s["name"], s["url"]) for s in SERVICES]
        )

    aws_results = [check_sqs(), check_s3()]

    components = list(service_results) + aws_results

    overall = "healthy"
    for c in components:
        if c["status"] == "unhealthy":
            overall = "unhealthy"
            break
        if c["status"] in ("degraded", "unknown") and overall == "healthy":
            overall = "degraded"

    return {"overall": overall, "components": components}


app.mount("/", StaticFiles(directory="public", html=True), name="public")

if __name__ == "__main__":
    reload = bool(os.getenv("RELOAD"))
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=reload)
