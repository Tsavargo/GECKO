from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


type Register = Callable[[str, Any], None]

@dataclass
class OutputMessage:
    key: str
    output: Any

@dataclass
class ErrorMessage:
    function: str
    error: str

@dataclass
class TimeMessage:
    function: str
    start: float
    end: float

type Message = OutputMessage | ErrorMessage | TimeMessage

@dataclass
class Task[Type]:
    data: Type
    handler: Callable[[Type, Register], None]
    function: str

@dataclass
class Batch:
    key: str
    tasks: list[Task]

@dataclass
class Function:
    name: str
    handler: Callable[[Any, Register], None]
    priority: int
