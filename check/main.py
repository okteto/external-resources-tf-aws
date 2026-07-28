import boto3
import json
import os
import tempfile
import urllib.request
import jinja2
import uvicorn

from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel
from typing import List, Optional


app = FastAPI()
env = jinja2.Environment(loader=jinja2.PackageLoader("main"), autoescape=jinja2.select_autoescape())
template = env.get_template("receipt.j2")

s3 = boto3.client('s3')
s3Bucket = os.getenv("BUCKET")
adminUrl = os.getenv("ADMIN")
checks = {}


def report_order(order_id, items, status):
    """Best-effort report of an order status to the admin portal so it can keep
    a persistent history. Failures are logged but never break the check flow."""
    if not adminUrl:
        return

    try:
        payload = json.dumps({
            "orderId": order_id,
            "items": [{"name": item.name} for item in items],
            "status": status,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{adminUrl}/api/orders",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(request, timeout=5)
        print(f"reported order {order_id} as {status} to the admin portal 🧾")
    except Exception as e:
        print(f"failed to report order {order_id} as {status}: {e}")


class Item(BaseModel):
    name: str
    price: Optional[float] = 0
    ready: Optional[bool] = False

class Check(BaseModel):
    orderId: str
    items: List[Item]
    total: Optional[float] = 0
    url: Optional[str] = ""


def upload_receipt(orderId: str, receipt: str):
    
    with tempfile.NamedTemporaryFile() as tmp:
        tmp.write(bytes(receipt, encoding='utf8'))
        tmp.seek(0)
        key = f'{orderId}.txt'
        try:
            s3.upload_fileobj(tmp, s3Bucket, key, ExtraArgs={'ContentType': 'text/file', 'ContentEncoding':'utf-8'})
            return f'/checks/{orderId}/receipt'
        except ClientError as e:
            print("failed to upload: ", e)
            return ""

@app.get("/healthz")
async def healthz():
    return {"message": "Check please 🫰!"}


@app.get("/checks", response_model=List[Check])
async def getChecks():
    response = []
    for checkID in checks:
        response.append(checks[checkID])

    return response

@app.post("/checks", status_code=200)
async def prepare_check(check: Check):
    # Validate that the order has items
    if not check.items or len(check.items) == 0:
        raise HTTPException(status_code=400, detail="Cannot submit order without any items 🚫")
    
    # calculate price
    total = 0
    for i in range(len(check.items)):
        item = check.items[i]
        price = len(item.name)
        check.items[i].price = price
        total += price

    check.total = total
    receipt = template.render(total=check.total, items=check.items, check_id=check.orderId)
    check.url = upload_receipt(check.orderId, receipt)
    checks[check.orderId] = check
    print(("The total for check {check_id} is: ${total} 🧮").format(check_id=check.orderId, total=check.total))
    
@app.get("/checks/{check_id}")
async def getCheck(check_id):
    if check_id in checks.keys():
        return checks[check_id]
    raise HTTPException(status_code=404, detail="Check not found 👎🏼")

@app.get("/checks/{check_id}/receipt")
async def getReceipt(check_id):
    
    key = f'{check_id}.txt'
    try:
        result = s3.get_object(Bucket=s3Bucket, Key=key)
        return StreamingResponse(content=result["Body"].iter_chunks())
    except ClientError as e:
        if e.response['Error']['Code'] == "404":
            raise HTTPException(status_code=404, detail="Receipt not found 👎🏼")
        else:
            raise


@app.delete("/checks/{check_id}")
async def payCheck(check_id):
    if check_id in checks.keys():
        # paying the check means the order has been picked up
        report_order(check_id, checks[check_id].items, "picked_up")
        del checks[check_id]
        return
    
    raise HTTPException(status_code=404, detail="Check not found 👎🏼")

app.mount("/", StaticFiles(directory="public", html=True), name="public")

if __name__ == "__main__":
   reload=bool(os.getenv("RELOAD"))
   uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=reload)