import multiprocessing
from collections.abc import Callable
from contextlib import suppress
from multiprocessing.connection import Connection
from typing import Any

from .datatypes import Function, Task
from .scheduler import Scheduler, execute



# HELPER
def workerLoop(connection: Connection) -> None:
    """The life of a worker: waits for a task, runs it, and again, until it receives None instead of a task"""
    while (task := connection.recv()) is not None:
        execute(task, connection)



# SCHEDULER
class PersistentScheduler(Scheduler):
    """Reuses worker processes between the tasks of a run, the workers are stopped when the run ends"""

    def __init__(self, functions: dict[str, Function], onExit: Callable[[str, Any], None], log: Callable[..., None]) -> None:
        super().__init__(functions, onExit, log)
        # The workers that are alive but have no task right now
        self.idle: list[tuple[Connection, multiprocessing.Process]] = []

    def spawn(self) -> tuple[Connection, multiprocessing.Process]:
        """Starts a new worker. The pipe works in both directions: tasks go to the worker, messages come back"""
        parentEnd, childEnd = self.context.Pipe()
        process = self.context.Process(target=workerLoop, args=[childEnd], daemon=True)
        process.start()
        childEnd.close()
        return parentEnd, process

    def dispatch(self, task: Task) -> None:
        """Gives the task to an idle worker, or to a new one if nobody is idle"""
        # Throws away the idle workers that died while they were waiting
        while self.idle and not self.idle[-1][1].is_alive():
            self.idle.pop()[0].close()
        connection, process = self.idle.pop() if self.idle else self.spawn()
        connection.send(task)
        self.busy[connection] = process
        self.running[connection] = task.function

    def release(self, connection: Connection) -> None:
        """The task is done, the worker is idle again and can get the next task"""
        self.idle.append((connection, self.busy.pop(connection)))

    def shutdown(self) -> None:
        """Tells the idle workers to stop (None instead of a task) and waits for them, then the common cleanup"""
        for connection, process in self.idle:
            with suppress(OSError):
                connection.send(None)
            connection.close()
            process.join()
        self.idle.clear()
        super().shutdown()
