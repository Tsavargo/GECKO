import importlib
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from awsutil import sqs
from scheduler import Function, OneShotScheduler, PersistentScheduler, Register, Scheduler, ForkJoinScheduler

logging.basicConfig(level=logging.INFO)

COMPOSITE_DIR: Path = Path(__file__).resolve().parent
QUEUE_URLS: dict[str, str] = json.loads(os.environ.get("QUEUE_URLS", "{}"))
SCHEDULER_NAME: str = os.environ.get("SCHEDULER", "persistent")
SCHEDULERS: dict[str, type[Scheduler]] = {
    "persistent": PersistentScheduler,
    "oneshot": OneShotScheduler,
    "forkjoin": ForkJoinScheduler
}

logger = logging.getLogger("composite")
logger.setLevel(logging.INFO)


def log(level: int, event: str, **fields: Any) -> None:
    logger.log(level, json.dumps({"time": datetime.now(timezone.utc).isoformat(), "event": event, **fields}, default=str))


def loadHandler(name: str) -> Callable[[Any, Register], None]:
    return importlib.import_module(f"{name}.process").process


def loadFunctions(config: dict) -> dict[str, Function]:
    if not config.get("functions"):
        raise ValueError("config.json: 'functions' must be a non-empty list")

    functions: dict[str, Function] = {}
    for entry in config["functions"]:
        if entry["input"] in functions:
            raise ValueError(f"config.json: input {entry['input']!r} is consumed by more than one function")
        functions[entry["input"]] = Function(entry["name"], loadHandler(entry["name"]), entry["priority"])
    return functions


def loadRoutes(config: dict, functions: dict[str, Function]) -> dict[str, str]:
    """Inverts the composite -> keys routing table into key -> composite"""
    routes: dict[str, str] = {}
    for composite, keys in config.get("routing", {}).items():
        for key in keys:
            if key in routes or key in functions:
                raise ValueError(f"config.json: input {key!r} is consumed by more than one function")
            routes[key] = composite
    return routes


def onExit(key: str, output: Any) -> None:
    if key in routes:
        # The send time is what a cut edge costs the sender: the empirical value of the edge's 'data' attribute
        startTime = time.perf_counter()
        sqs.publishMessage(QUEUE_URLS[routes[key]], output, key)
        sendMs = round((time.perf_counter() - startTime) * 1000, 3)
        log(logging.INFO, "MESSAGE_SENT", key=key, target=routes[key], sendMs=sendMs, bytes=len(json.dumps(output)))
    else:
        log(logging.INFO, "PIPELINE_FINISHED", key=key, output=output)


config = json.loads(COMPOSITE_DIR.joinpath("config.json").read_text(encoding="utf-8"))
functions = loadFunctions(config)
routes = loadRoutes(config, functions)

if SCHEDULER_NAME not in SCHEDULERS:
    raise ValueError(f"SCHEDULER: unknown scheduler {SCHEDULER_NAME!r}, expected one of {list(SCHEDULERS)}")
scheduler = SCHEDULERS[SCHEDULER_NAME](functions, onExit, log)

if routes:
    sqs.sqsClient()

coldStart = True


def lambda_handler(event: dict[str, Any], context: Any) -> None:
    global coldStart
    record = event["Records"][0]
    key = record["messageAttributes"]["key"]["stringValue"]
    # Time from sending the message to starting this invocation: the invocation delay between composites (DELAY)
    queueDelayMs = time.time() * 1000 - int(record["attributes"]["SentTimestamp"])
    log(
        logging.INFO,
        "INVOCATION_STARTED",
        key=key,
        queueDelayMs=round(queueDelayMs, 3),
        coldStart=coldStart,
        receiveCount=int(record["attributes"]["ApproximateReceiveCount"]),
    )
    coldStart = False
    scheduler.submit(key, json.loads(record["body"]))
    scheduler.run()
