from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

from .datatypes import Function, Task
from .scheduler import Scheduler, execute



# SCHEDULER
class OneShotScheduler(Scheduler):
    """Forks a fresh process for every task, the process exits when the task is done"""

    def __init__(self, functions: dict[str, Function], onExit: Callable[[str, Any], None], log: Callable[..., None]) -> None:
        super().__init__(functions, onExit, log)
        # The workers whose task is done, but whose process has not exited yet
        self.finished: set[Connection] = set()

    def dispatch(self, task: Task) -> None:
        """Starts a new process for the task. The process writes into the pipe, the scheduler reads from it"""
        reader, writer = self.context.Pipe(duplex=False)
        process = self.context.Process(target=execute, args=(task, writer))
        process.start()
        # The scheduler does not write, and the pipe only closes when nobody holds the writing end
        writer.close()
        self.busy[reader] = process
        self.running[reader] = task.function

    def release(self, connection: Connection) -> None:
        """The task is done. The worker stays busy until its process exits, so only remembers that it finished"""
        self.finished.add(connection)

    def reap(self, connection: Connection) -> None:
        """The worker closed its connection: after a finished task this is the normal exit, otherwise it died"""
        if connection in self.finished:
            self.finished.remove(connection)
            self.retire(connection)
        else:
            super().reap(connection)

    def shutdown(self) -> None:
        """Forgets the finished workers, then the common cleanup"""
        self.finished.clear()
        super().shutdown()
