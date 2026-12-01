import multiprocessing
from abc import ABC, abstractmethod
from collections.abc import Callable
from multiprocessing.connection import Connection, wait
import os
import time
import traceback
from typing import Any
import logging

from .datatypes import ErrorMessage, Function, Message, OutputMessage, Task, TimeMessage
from .priorityqueue import PriorityQueue



# HELPER
def workerLimit() -> int:
    """How many workers may run at the same time: one for every full vCPU (1769 MB of Lambda memory), but at least one"""
    limit = os.process_cpu_count() or 1
    memory = os.environ.get("AWS_LAMBDA_FUNCTION_MEMORY_SIZE")
    if memory:
        limit = min(limit, int(memory) // 1769)
    return max(1, limit)


def execute(task: Task, connection: Connection) -> None:
    """Runs one task in a worker. Everything goes back to the scheduler on the connection: the outputs of the task,
    an error message if it failed, and at the end its running time (this is always the last message of a task)"""

    def register(key: str, output: Any) -> None:
        connection.send(OutputMessage(key, output))

    start = time.perf_counter()
    try:
        task.handler(task.data, register)
    except (Exception, SystemExit):
        connection.send(ErrorMessage(task.function, traceback.format_exc()))
    connection.send(TimeMessage(task.function, start, time.perf_counter()))



# SCHEDULER
class Scheduler(ABC):
    """The common part of every scheduler

    The scheduler runs in the main process of the composite function. The tasks wait in a priority queue and run in
    worker processes, at most 'limit' at the same time. A worker sends its outputs back on a pipe. If the key of an
    output belongs to a function of this composite, it becomes a new task, otherwise it leaves the composite (onExit)

    The subclasses only decide how a worker is started and what happens to it after its task
    """

    def __init__(self, functions: dict[str, Function], onExit: Callable[[str, Any], None], log: Callable[..., None]) -> None:
        # The functions of this composite by their input key
        self.functions = functions
        # Called with every output that no function of this composite consumes
        self.onExit = onExit
        self.log = log
        # Number of priority levels (0 is the highest priority)
        self.depth = max((function.priority for function in functions.values()), default=0) + 1
        # The tasks that wait for a free worker
        self.queue = PriorityQueue[Task](self.depth)
        self.limit = workerLimit()
        self.context = multiprocessing.get_context("fork")
        # The workers that run a task right now, by the connection the scheduler reads them on
        self.busy: dict[Connection, multiprocessing.Process] = {}
        # The function whose task each busy worker runs right now, so a worker that dies can be named in the log
        self.running: dict[Connection, str] = {}

    @abstractmethod
    def dispatch(self, task: Task) -> None:
        """Start the task on a worker and register its connection in self.busy and its function in self.running"""

    @abstractmethod
    def release(self, connection: Connection) -> None:
        """Called when the worker behind the connection has finished its task"""

    def submit(self, key: str, output: Any) -> None:
        """Entry point for every output: the initial input and the outputs of the workers"""
        function = self.functions.get(key)
        if function is None:
            self.onExit(key, output)
        else:
            self.enqueue(key, Task(output, function.handler, function.name), function.priority)

    def enqueue(self, key: str, task: Task, priority: int) -> None:
        """Puts the task into the queue of the waiting tasks"""
        self.queue.register(task, priority)

    def handle(self, message: Message) -> None:
        """Processes one message of a worker: an output goes on to submit, a running time or an error is logged"""
        match message:
            case OutputMessage(key, output):
                self.submit(key, output)
            case TimeMessage(function, start, end):
                self.log(logging.INFO, "TASK_FINISHED", function=function, durationMs=round((end - start) * 1000, 3))
            case ErrorMessage(function, error):
                self.log(logging.ERROR, "TASK_FAILED", function=function, error=error)
            case _:
                self.log(logging.WARNING, "UNKNOWN_MESSAGE", message=repr(message))

    def retire(self, connection: Connection) -> multiprocessing.Process:
        """Removes a worker that has exited: closes its connection and waits for its process"""
        process = self.busy.pop(connection)
        connection.close()
        process.join()
        return process

    def reap(self, connection: Connection) -> None:
        """Called when a worker closed its connection. Here it means that the worker died in the middle of a task"""
        function = self.running.pop(connection, None)
        self.log(logging.WARNING, "WORKER_DIED", function=function, exitCode=self.retire(connection).exitcode)

    def shutdown(self) -> None:
        """Cleans up at the end of a run: kills the workers that still run and drops the waiting tasks"""
        for connection, process in self.busy.items():
            process.kill()
            connection.close()
            process.join()
        self.busy.clear()
        self.running.clear()
        self.queue.clear()

    def collect(self) -> None:
        """Waits until at least one busy worker has something to say and reads one message from each of them"""
        for connection in wait(list[Connection](self.busy)):
            try:
                message = connection.recv()
            except EOFError:
                # The other end of the pipe is closed: the process of the worker is gone
                self.reap(connection)
                continue
            self.handle(message)
            # The running time is the last message of a task, so the worker has finished
            if isinstance(message, TimeMessage):
                self.running.pop(connection, None)
                self.release(connection)

    def drain(self) -> None:
        """Runs the queued tasks (and the tasks they produce) until nothing is queued or running"""
        while True:
            # Starts the waiting tasks with the highest priority while there is a free worker
            while len(self.busy) < self.limit and (task := self.queue.pop()) is not None:
                self.dispatch(task)
            # Nothing runs and nothing could be started: everything is done
            if not self.busy:
                return
            self.collect()

    def run(self) -> None:
        """Runs one invocation: works until there is no task left, then cleans up (also if something went wrong)"""
        try:
            self.drain()
        finally:
            self.shutdown()
