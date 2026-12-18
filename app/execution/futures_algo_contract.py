"""Strict offline contract and demo-only read query; no order mutation."""

from __future__ import annotations

import hashlib
import hmac
import re
from decimal import Decimal
from typing import Any

from app.auto_trading.protective_exit_journal import Intent, validate_payloads
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker

PATH = "/fapi/v1/algoOrder"


def credential_binding(broker: BinanceFuturesTestnetBroker) -> str:
    if broker.base_url != BinanceFuturesTestnetBroker.TESTNET_BASE_URL:
        raise ValueError("demo host required")
    message = f"futures-algo-demo:{broker.api_key}".encode()
    return hmac.new(broker.api_secret.encode(), message, hashlib.sha256).hexdigest()


def request_payload(intent: Intent, leg: str) -> dict[str, str]:
    validate_payloads(intent)
    if not intent.payloads or leg not in {"sl", "tp"}:
        raise ValueError("complete protective intent required")
    row = dict(intent.payloads[0 if leg == "sl" else 1])
    if not re.fullmatch(r"[.A-Za-z0-9_:/-]{1,36}", row["clientAlgoId"]):
        raise ValueError("invalid client ID")
    if not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,18})?", row["triggerPrice"]):
        raise ValueError("invalid trigger format")
    return row


def classify_error(code: object) -> str:
    if type(code) is not int:
        return "UNKNOWN"
    if code == -2013:
        return "NOT_FOUND_UNCONFIRMED"
    if code in {-1006, -1007}:
        return "AMBIGUOUS"
    if code == -4116:
        return "DUPLICATE_UNCONFIRMED"
    return "UNKNOWN"


def validate_response(expected: dict[str, str], row: object) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ValueError("invalid algo response")
    for key in ("clientAlgoId", "symbol", "side", "positionSide", "algoType", "workingType"):
        if row.get(key) != expected[key]:
            raise ValueError("algo identity mismatch")
    if row.get("orderType") != expected["type"] or row.get("closePosition") is not True:
        raise ValueError("algo type mismatch")
    trigger = row.get("triggerPrice")
    if not isinstance(trigger, str) or not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,18})?", trigger):
        raise ValueError("invalid response trigger")
    if Decimal(trigger) != Decimal(expected["triggerPrice"]):
        raise ValueError("trigger mismatch")
    algo_id = row.get("algoId")
    if type(algo_id) is not int or not 0 < algo_id < 2**63:
        raise ValueError("invalid algo ID")
    status = row.get("algoStatus")
    if not isinstance(status, str) or status not in {
        "NEW", "TRIGGERING", "TRIGGERED", "FINISHED", "CANCELED", "EXPIRED", "REJECTED",
    }:
        raise ValueError("unknown algo status")
    # Even FINISHED is not evidence of a filled exit or flat position.
    return {
        "algo_id": str(algo_id), "algo_status": status,
        "stage": "IDENTITY_MATCH_REVIEW_REQUIRED",
        "fills_verified": False, "submit_authorized": False, "restart_authorized": False,
    }


def query(broker: BinanceFuturesTestnetBroker, intent: Intent, leg: str) -> dict[str, Any]:
    expected = request_payload(intent, leg)
    if not hmac.compare_digest(credential_binding(broker), intent.account_binding):
        raise ValueError("credential binding mismatch")
    try:
        row = broker._request("GET", PATH, params={"clientAlgoId": expected["clientAlgoId"]}, signed=True)
    except (RuntimeError, OSError):
        # Existing broker flattens HTTP errors. Never infer rejection from exception text.
        return {"stage": "QUERY_UNCONFIRMED", "submit_authorized": False, "restart_authorized": False}
    if isinstance(row, dict) and "code" in row:
        return {
            "stage": classify_error(row["code"]), "submit_authorized": False,
            "restart_authorized": False,
        }
    return validate_response(expected, row)
